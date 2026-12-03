import http.client
import json
import copy
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from car_base.model import load_config
from car_base.network_status import NetworkInfo, DEFAULT_PATH, router_lease, split_nmcli, lan_address
from car_base.web_server import WebApp, Server, ListenerManager, password_record


class NetworkStatusTests(unittest.TestCase):
    def test_escaped_wifi_names(self):
        self.assertEqual(split_nmcli(r'*:wifi\:lab:p2p0:77'),['*','wifi:lab','p2p0','77'])

    def test_only_current_router_lease_in_car_subnet_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'leases'
            p.write_text('200 aa:bb:cc:dd:ee:ff 192.168.66.22 other *\n'
                '20 d8:32:14:e3:d5:6b 192.168.66.23 expired *\n'
                '200 d8:32:14:e3:d5:6b 10.10.24.23 other-network *\n'
                '200 d8:32:14:e3:d5:6b 192.168.66.24 tenda *\n')
            result=router_lease([p],['d8:32:14:e3:d5:6b'],'192.168.66.1',now=100)
            self.assertEqual(result['ip'],'192.168.66.24')

    def test_snapshot_never_runs_network_commands(self):
        info=NetworkInfo()
        info.cached={'available':True,'router':{'lease':{'ip':'192.168.66.24'},
            'known_macs':['d8:32:14:e3:d5:6b']},'_neighbors':{'192.168.66.25':'d8:32:14:e3:d5:6b'}}
        with patch.object(info,'command',side_effect=AssertionError('request must use cache')):
            self.assertTrue(info.snapshot('192.168.66.24')['request_via_router'])
            self.assertTrue(info.snapshot('192.168.66.25')['request_via_router'])
            self.assertFalse(info.snapshot('192.168.66.111')['request_via_router'])
            self.assertNotIn('_neighbors',info.snapshot())

    def test_collector_handles_missing_wifi_metadata(self):
        info=NetworkInfo()
        addresses=[{'ifname':'p2p0','flags':['UP','LOWER_UP'],'addr_info':[{'local':'10.10.24.168','scope':'global'}]},
            {'ifname':'wlan0','flags':['UP','LOWER_UP'],'addr_info':[{'local':'192.168.66.1','scope':'global'}]}]
        routes=[{'dst':'default','dev':'p2p0','gateway':'10.10.24.1','metric':602}]
        def command(args):
            if args[:3]==['ip','-j','-4']:return json.dumps(addresses if 'addr' in args else routes)
            if args[0]=='nmcli':raise RuntimeError('unavailable')
            return '[]'
        with patch.object(info,'command',side_effect=command):
            value=info.collect()
        self.assertTrue(value['available'])
        self.assertEqual(value['hotspot']['addresses'],['192.168.66.1'])
        self.assertEqual(value['upstream']['gateway'],'10.10.24.1')
        self.assertTrue(value['warnings'])

    def test_only_rfc1918_addresses_can_be_opened(self):
        for value in ('10.10.24.168','192.168.66.1','172.20.0.1'):self.assertTrue(lan_address(value))
        for value in ('0.0.0.0','127.0.0.1','8.8.8.8','169.254.1.2','::1'):self.assertFalse(lan_address(value))

    def test_access_settings_protect_current_address_and_sensor_interface(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'network.json';path.write_text(DEFAULT_PATH.read_text());info=NetworkInfo(path)
            info.cached={'available':True,'interfaces':[
                {'name':'p2p0','mac':'aa:bb:cc:dd:ee:01','role':'uplink','addresses':['10.10.24.168']},
                {'name':'eth2','mac':'aa:bb:cc:dd:ee:02','role':'sensor','addresses':['192.168.1.50']}]}
            with self.assertRaises(ValueError):info.save_access({'interface_macs':[]},'10.10.24.168',['192.168.66.1'])
            with self.assertRaises(ValueError):info.save_access({'interface_macs':['aa:bb:cc:dd:ee:02']},'192.168.66.1',['192.168.66.1'])
            result=info.save_access({'interface_macs':['aa:bb:cc:dd:ee:01']},'192.168.66.1',['192.168.66.1'])
            self.assertEqual(result,['aa:bb:cc:dd:ee:01'])
            self.assertEqual(json.loads(path.read_text())['enabled_interface_macs'],result)

    def test_explicit_address_add_remove_and_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'network.json';path.write_text(DEFAULT_PATH.read_text());info=NetworkInfo(path)
            info.cached={'available':True,'interfaces':[
                {'name':'eth1','mac':'aa:bb:cc:dd:ee:01','role':'wired','addresses':['192.168.20.55']},
                {'name':'eth2','mac':'aa:bb:cc:dd:ee:02','role':'sensor','addresses':['192.168.1.50']}]}
            original=info.config()
            for address in ('8.8.8.8','0.0.0.0','192.168.20.99','192.168.1.50','http://192.168.20.55:8080/'):
                with self.assertRaises(ValueError):
                    info.save_access({'action':'add','address':address},'192.168.66.1',['192.168.66.1'])
                self.assertEqual(info.config(),original)
            with patch.object(info,'command',side_effect=AssertionError('must not change IPs')):
                for _ in range(2):info.save_access({'action':'add','address':'192.168.20.55'},'192.168.66.1',['192.168.66.1'])
            self.assertEqual(info.config()['enabled_addresses'],['192.168.20.55'])
            self.assertEqual(info.config()['enabled_interface_macs'],original['enabled_interface_macs'])
            with self.assertRaises(ValueError):
                info.save_access({'action':'remove','address':'192.168.20.55'},'192.168.20.55',['192.168.66.1'])
            info.save_access({'action':'remove','address':'192.168.20.55'},'192.168.66.1',['192.168.66.1'])
            self.assertEqual(info.config()['enabled_addresses'],[])


class NetworkApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'network.json'
        self.original=json.loads(DEFAULT_PATH.read_text())
        self.path.write_text(json.dumps(self.original))
        self.app=WebApp(load_config(DEFAULT_PATH.parent/'base_controller.json'),
                        password_record('network-test-only'),network_config=self.path)
        self.server=Server(('127.0.0.1',0),self.app)
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.worker.start();self.cookie='';self.csrf=''

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.worker.join(timeout=2);self.temp.cleanup()

    def call(self,method,path,value=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        headers={'Content-Type':'application/json'}
        if self.cookie:headers['Cookie']=self.cookie
        connection.request(method,path,None if value is None else json.dumps(value),headers)
        response=connection.getresponse();data=json.loads(response.read());cookie=response.getheader('Set-Cookie')
        if cookie:self.cookie=cookie.split(';',1)[0]
        status=response.status;connection.close();return status,data

    def login(self):
        status,data=self.call('POST','/api/login',{'username':'norco','password':'network-test-only'})
        self.assertEqual(status,200);self.csrf=data['csrf']

    def record(self):
        return {'router_name':'测试腾达','router_admin_ip':'192.168.66.2',
                'router_ssid_24g':'Car-Tenda','router_ssid_5g':'Car-Tenda-5G','router_mode':'wisp'}

    def test_network_information_requires_login(self):
        self.assertEqual(self.call('GET','/api/network')[0],401)
        self.login();self.assertEqual(self.call('GET','/api/network')[0],200)

    def test_diagnostic_and_router_wifi_reads_require_a_session(self):
        for route in ('/api/v1/diagnostics/status', '/api/v1/network/router-wifi'):
            self.assertEqual(self.call('GET', route)[0], 401)
        self.login()
        fixture = {'available': True, 'radios': [
            {'band': '2.4GHz', 'ssid': 'car', 'password': 'fixture-only'},
            {'band': '5GHz', 'ssid': 'car', 'password': 'fixture-only'},
        ]}
        with patch('car_base.web_server.router_wifi_snapshot', return_value=fixture):
            code, value = self.call('GET', '/api/v1/network/router-wifi')
        self.assertEqual(code, 200)
        self.assertEqual(value['radios'][0]['ssid'], 'car')
        with patch.object(self.app, 'gateway_status', return_value={'available': False}), \
             patch.object(self.app, 'status', return_value={'status': {'state': 'DISABLED'}}):
            code, value = self.call('GET', '/api/v1/diagnostics/status')
        self.assertEqual(code, 200)
        self.assertEqual(value['version'], '1.0.2')
        self.assertEqual(value['speed_protection']['state'], 'unavailable')

    def test_save_requires_csrf_and_preserves_network_addresses(self):
        self.login()
        self.assertEqual(self.call('POST','/api/network/settings',{'csrf':'wrong',**self.record()})[0],403)
        self.assertEqual(json.loads(self.path.read_text()),self.original)
        with patch('car_base.network_status.subprocess.run',side_effect=AssertionError('save must not change networking')):
            self.assertEqual(self.call('POST','/api/network/settings',{'csrf':self.csrf,**self.record()})[0],200)
        saved=json.loads(self.path.read_text())
        self.assertEqual(saved['router_name'],'测试腾达')
        self.assertEqual(saved['hotspot_address'],self.original['hotspot_address'])
        self.assertEqual(saved['router_macs'],self.original['router_macs'])

    def test_password_and_public_admin_address_are_rejected(self):
        self.login()
        bad={**self.record(),'router_password':'must-not-save'}
        self.assertEqual(self.call('POST','/api/network/settings',{'csrf':self.csrf,**bad})[0],400)
        bad={**self.record(),'router_admin_ip':'8.8.8.8'}
        self.assertEqual(self.call('POST','/api/network/settings',{'csrf':self.csrf,**bad})[0],400)
        self.assertEqual(json.loads(self.path.read_text()),self.original)

    def test_access_change_disabled_without_service_option(self):
        self.login()
        self.assertEqual(self.call('POST','/api/network/access',{'csrf':self.csrf,'interface_macs':[]})[0],403)

    def test_address_api_requires_login_and_csrf_and_preserves_interface_selection(self):
        self.app.listener_manager=SimpleNamespace(configurable=True,required=['127.0.0.1'])
        self.app.network.cached={'available':True,'interfaces':[
            {'name':'eth1','mac':'aa:bb:cc:dd:ee:01','role':'wired','addresses':['192.168.20.55']}]}
        request={'action':'add','address':'192.168.20.55'}
        self.assertEqual(self.call('POST','/api/network/access',request)[0],401)
        self.login()
        self.assertEqual(self.call('POST','/api/network/access',{**request,'csrf':'wrong'})[0],403)
        self.assertEqual(self.call('POST','/api/network/access',{**request,'csrf':self.csrf})[0],200)
        self.assertEqual(self.app.network.config()['enabled_addresses'],['192.168.20.55'])
        self.assertEqual(self.app.network.config()['enabled_interface_macs'],self.original['enabled_interface_macs'])
        self.assertEqual(self.call('POST','/api/network/access',{'csrf':self.csrf,'action':'remove','address':'192.168.20.55'})[0],200)
        self.assertEqual(self.app.network.config()['enabled_addresses'],[])


class DynamicListenerTests(unittest.TestCase):
    def test_explicit_local_address_listener_does_not_follow_dhcp(self):
        class FakeNetwork:
            def __init__(self):self.address='127.0.0.2';self.explicit=['127.0.0.2']
            def snapshot(self,*args):return {'available':True,'interfaces':[
                {'mac':'test-mac','role':'wired','addresses':[self.address]}]}
            def config(self):return {'enabled_addresses':self.explicit}
        app=WebApp(load_config(DEFAULT_PATH.parent/'base_controller.json'),password_record('listener-test-only'))
        app.network=FakeNetwork();manager=ListenerManager(['127.0.0.1'],0,app,True);app.listener_manager=manager
        with patch('car_base.web_server.lan_address',side_effect=lambda ip:ip.startswith('127.')):
            try:
                manager.sync();self.assertEqual(manager.snapshot()['listening_addresses'],['127.0.0.1','127.0.0.2'])
                conn=http.client.HTTPConnection('127.0.0.2',manager.port,timeout=2)
                conn.request('GET','/');reply=conn.getresponse();reply.read();self.assertEqual(reply.status,200);conn.close()
                app.network.address='127.0.0.3';manager.sync()
                self.assertEqual(manager.snapshot()['listening_addresses'],['127.0.0.1'])
                app.network.address='127.0.0.2';manager.sync()
                self.assertTrue(manager.is_listening('127.0.0.2'))
                app.network.explicit=[];manager.sync()
                self.assertEqual(manager.snapshot()['listening_addresses'],['127.0.0.1'])
            finally:manager.close()

    def test_add_replace_remove_listener_preserves_fixed_entry(self):
        class FakeNetwork:
            def __init__(self):
                self.address='127.0.0.2';self.available=True;self.selected=[]
            def snapshot(self,*args):
                return {'available':self.available,'interfaces':[{'name':'test-interface',
                    'mac':'test-mac','role':'wired','addresses':[self.address]}]}
            def config(self):return {'enabled_interface_macs':self.selected}
        app=WebApp(load_config(DEFAULT_PATH.parent/'base_controller.json'),password_record('listener-test-only'))
        network=FakeNetwork();app.network=network
        manager=ListenerManager(['127.0.0.1'],0,app,True);app.listener_manager=manager
        def status(address):
            conn=http.client.HTTPConnection(address,manager.port,timeout=2)
            try:conn.request('GET','/');reply=conn.getresponse();reply.read();return reply.status
            finally:conn.close()
        # Use isolated loopback aliases as stand-ins; production filtering is
        # independently tested above and no real interface/IP is changed.
        with patch('car_base.web_server.lan_address',side_effect=lambda ip:ip.startswith('127.')):
            try:
                manager.sync();self.assertEqual(status('127.0.0.1'),200)
                network.selected=['test-mac'];manager.sync();self.assertEqual(status('127.0.0.2'),200)
                persistent=http.client.HTTPConnection('127.0.0.2',manager.port,timeout=2)
                persistent.request('GET','/');response=persistent.getresponse();response.read()
                self.assertEqual(response.status,200)
                network.available=False;manager.sync();self.assertEqual(status('127.0.0.2'),200)
                network.available=True;network.address='127.0.0.3';manager.sync()
                persistent.request('GET','/');response=persistent.getresponse();response.read()
                self.assertEqual(response.status,503)
                persistent.close()
                self.assertEqual(status('127.0.0.3'),200)
                with self.assertRaises(OSError):status('127.0.0.2')
                network.selected=[];manager.sync()
                with self.assertRaises(OSError):status('127.0.0.3')
                self.assertEqual(status('127.0.0.1'),200)
            finally:manager.close()


if __name__=='__main__':unittest.main()

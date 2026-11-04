"""Offline protocol and transaction tests; no router/device calls."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import urllib.parse
import urllib.error
import sys

from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
from cryptography.hazmat.primitives.padding import PKCS7

from apply_host_config import apply_transaction,validate_candidates,check_link_identity,validate_service_states
from router_protocol import wisp_payload,lan_payload,encrypted_form,ApplySession,IV
import configure_router_lan as workflow

class RouterLanTests(unittest.TestCase):
    def test_inactive_ros_service_is_preserved_not_started_by_network_work(self):
        states={'car-base-controller.service':{'ActiveState':'active'},'car-web-controller.service':{'ActiveState':'active'},'h7-web-gateway.service':{'ActiveState':'inactive'}}
        validate_service_states(states)
        with self.assertRaises(RuntimeError):validate_service_states({**states,'car-base-controller.service':{'ActiveState':'inactive'}})
        with self.assertRaises(RuntimeError):validate_service_states({**states,'h7-web-gateway.service':{'ActiveState':'activating'}})

    def test_ipv4_json_without_mac_uses_sysfs_and_keeps_identity_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'eth0').mkdir();(root/'eth0/address').write_text('10:0c:29:01:b1:34\n')
            row={'ifname':'eth0','flags':['UP','LOWER_UP'],'addr_info':[{'local':'192.168.30.66'}]}
            check_link_identity(row,'eth0','10:0c:29:01:b1:34',sysfs=root)
            with self.assertRaises(RuntimeError):check_link_identity(row,'eth0','wrong-mac',sysfs=root)
            with self.assertRaises(RuntimeError):check_link_identity({**row,'flags':['UP']},'eth0','10:0c:29:01:b1:34',sysfs=root)

    def test_mode_change_preserves_existing_upstream(self):
        before={'wl_mode':'apclient','ssid':'测试网络','security':'wpapsk','wpapsk_type':'wpa2','wpapsk_crypto':'aes',
                'wpapsk_key':'simulation-only-key','wifi_chkHz':'1','mac':'02:00:00:00:00:01','handset':'0'}
        after=wisp_payload(before)
        self.assertEqual({k for k in before if after[k]!=before[k]},{'wl_mode'})
        self.assertEqual(after['wpapsk_key'],before['wpapsk_key'])
        self.assertEqual(after['wl_mode'],'wisp')

    def test_missing_or_unexpected_upstream_rejected(self):
        for before in ({'wl_mode':'apclient'},{'wl_mode':'unknown'}):
            with self.assertRaises(ValueError):wisp_payload(before)

    def test_dhcp_pool_excludes_robot_and_keeps_dns_policy(self):
        value=lan_payload({'leaseTime':'86400','lanDnsAuto':'1','lanDns1':'','lanDns2':''})
        self.assertEqual(value['lanIp'],'192.168.30.1');self.assertEqual(value['startIp'],'192.168.30.100')
        self.assertEqual(value['endIp'],'192.168.30.200');self.assertEqual(value['lanDnsAuto'],'1')
        self.assertEqual(value['lanDns1'],'')

    def test_encrypted_form_round_trips_unicode_and_percent_encoding(self):
        key=b'0123456789abcdef';payload={'wl_mode':'wisp','ssid':'测试网络 A','wpapsk_key':'simulation-only-key'}
        import base64
        cipher=Cipher(algorithms.AES(key),modes.CBC(IV)).decryptor()
        plain=cipher.update(base64.b64decode(encrypted_form(payload,key)))+cipher.finalize()
        unpad=PKCS7(128).unpadder();plain=unpad.update(plain)+unpad.finalize()
        self.assertEqual(urllib.parse.parse_qs(plain.decode()),{k:[v] for k,v in payload.items()})

    def test_unapproved_write_or_backup_never_contacts_router(self):
        session=ApplySession('http://10.10.24.50');session.opener=Mock()
        with self.assertRaises(RuntimeError):session.submit('/goform/WifiExtraSet',{})
        session.apply_enabled=True
        with self.assertRaises(ValueError):session.submit('/goform/Reboot',{})
        with self.assertRaises(ValueError):session.restore_backup(b'untrusted backup')
        session.opener.open.assert_not_called()

    def fixture(self,folder):
        paths={name:Path(folder)/name for name in ('a','b')}
        for name,path in paths.items():path.write_bytes(('old-'+name).encode());path.chmod(0o640)
        before={name:path.read_bytes() for name,path in paths.items()}
        return paths,before,{name:('new-'+name).encode() for name in paths}

    def test_failed_verification_restores_original_bytes_and_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            paths,before,after=self.fixture(folder);restart=Mock()
            def fail():raise RuntimeError('simulated validation failure')
            with self.assertRaises(RuntimeError):apply_transaction(paths,after,Path(folder)/'backup',fail,restart,expected_before=before)
            self.assertEqual({k:p.read_bytes() for k,p in paths.items()},before)
            self.assertEqual(restart.call_count,2)
            self.assertTrue(all(p.stat().st_mode&0o777==0o640 for p in paths.values()))

    def test_preexisting_concurrent_edit_aborts_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            paths,before,after=self.fixture(folder);paths['a'].write_bytes(b'external change');restart=Mock()
            with self.assertRaises(RuntimeError):apply_transaction(paths,after,Path(folder)/'backup',lambda:None,restart,expected_before=before)
            self.assertEqual(paths['a'].read_bytes(),b'external change');self.assertFalse((Path(folder)/'backup').exists())
            restart.assert_not_called()

    def test_postwrite_concurrent_edit_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            paths,before,after=self.fixture(folder)
            def fail():paths['a'].write_bytes(b'external change');raise RuntimeError('concurrent editor')
            with self.assertRaises(RuntimeError):apply_transaction(paths,after,Path(folder)/'backup',fail,lambda:None,expected_before=before)
            self.assertEqual(paths['a'].read_bytes(),b'external change')

    def test_candidate_cannot_publish_sensor_or_change_company_access(self):
        old={'avahi-daemon.conf':b'[server]\nallow-interfaces=p2p0,wlan0\n','web_network.json':b'{"router_admin_ip":"10.10.24.55","router_mode":"repeater","enabled_interface_macs":["company"]}'}
        new={'avahi-daemon.conf':b'[server]\nallow-interfaces=p2p0,wlan0,eth0\n','web_network.json':json.dumps({'router_admin_ip':'192.168.30.1','router_mode':'wisp','enabled_interface_macs':['company']}).encode()}
        validate_candidates(old,new)
        with self.assertRaises(ValueError):validate_candidates(old,{**new,'avahi-daemon.conf':new['avahi-daemon.conf'].replace(b'eth0',b'eth2')})
        bad=json.loads(new['web_network.json']);bad['enabled_interface_macs']=[]
        with self.assertRaises(ValueError):validate_candidates(old,{**new,'web_network.json':json.dumps(bad).encode()})

class WorkflowTests(unittest.TestCase):
    def simulate(self,mode_timeout=False,lan_reject=False):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'private').mkdir()
            before={'wl_mode':'apclient','ssid':'test-upstream','security':'wpapsk','wpapsk_type':'wpa2','wpapsk_crypto':'aes',
                'wpapsk_key':'simulation-only-key','wifi_chkHz':'1','mac':'02:00:00:00:00:01','handset':'0'}
            (root/'private/wisp_before.json').write_text(json.dumps(before));events=[]
            a,b,c=Mock(),Mock(),Mock()
            a.json_read.return_value=before
            b.json_read.side_effect=lambda path:before if path.endswith('WifiExtraGet') else {'leaseTime':'86400','lanDnsAuto':'1','lanDns1':'','lanDns2':''}
            c.json_read.return_value={'dhcpEn':'1','startIp':'192.168.30.100','endIp':'192.168.30.200'}
            def mode_submit(path,payload):
                events.append(path)
                if mode_timeout:raise urllib.error.URLError('simulated lost reboot response')
            def lan_submit(path,payload):
                events.append(path)
                if lan_reject:raise urllib.error.HTTPError('http://test',400,'rejected',{},None)
            a.submit.side_effect=mode_submit;b.submit.side_effect=lan_submit
            statuses=[(a,{'workMode':'client+ap'}),(b,{'workMode':'wisp'}),(c,{'workMode':'wisp','lanIP':'192.168.30.1','wl24gName':'Tenda_E3D560','wl5gName':'Tenda_E3D560_5G'})]
            def host_action(**kwargs):
                if kwargs.get('precheck'):events.append('precheck');return {'event':'host_precheck_passed','applied':False}
                events.append('host');return {'backup':'/simulation','company_ip':'10.10.24.172'}
            with patch.object(workflow,'ROOT',root),patch.object(workflow,'verify_local_plan',return_value={'company_ip_before':'10.10.24.172'}),patch.object(workflow,'connect_router',side_effect=statuses),\
                    patch.object(workflow,'wait_client'),patch.object(workflow,'reconnect_tenda'),patch.object(workflow,'emit'),\
                    patch.object(workflow.subprocess,'Popen') as watcher,patch.object(workflow,'run',side_effect=AssertionError('Unexpected real command')),\
                    patch.object(workflow,'host_action',side_effect=host_action) as host,\
                    patch.object(workflow,'client_verify',return_value={'router_company_uplink_reachable':True}) as client,\
                    patch.object(workflow,'rollback_router',return_value={'restored':True}) as rollback:
                workflow.worker('simulation-only-admin')
                result=json.loads((root/'apply_result.json').read_text())
                return {'events':events,'result':result,'mode_calls':a.submit.call_count,'lan_calls':b.submit.call_count,'host_calls':host.call_count,'rollback_calls':rollback.call_count,'watcher_stopped':watcher.return_value.terminate.called}

    def test_success_applies_host_only_after_router_lan(self):
        result=self.simulate()
        self.assertEqual(result['events'],['precheck','/goform/WifiExtraSet','/goform/AdvSetLanip','host'])
        self.assertEqual(result['result']['status'],'applied_verified');self.assertTrue(result['watcher_stopped'])

    def test_ambiguous_reboot_response_is_not_retried(self):
        result=self.simulate(mode_timeout=True)
        self.assertEqual(result['mode_calls'],1);self.assertEqual(result['result']['status'],'applied_verified')

    def test_lan_rejection_rolls_back_without_publishing_unisolated_mdns(self):
        result=self.simulate(lan_reject=True)
        self.assertNotIn('host',result['events']);self.assertEqual(result['host_calls'],1);self.assertEqual(result['rollback_calls'],1)
        self.assertEqual(result['result']['status'],'failed');self.assertTrue(result['watcher_stopped'])

    def test_recovery_watcher_requires_apply(self):
        with patch.object(sys,'argv',['configure_router_lan.py','--watch-client']),patch.object(workflow,'watch_client') as watch:
            with self.assertRaises(RuntimeError):workflow.main()
            watch.assert_not_called()

if __name__=='__main__':unittest.main()

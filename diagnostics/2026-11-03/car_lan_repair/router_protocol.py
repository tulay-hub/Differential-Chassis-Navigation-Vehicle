"""Narrow protocol definitions derived from this router's normal firmware UI."""
import base64
import hashlib
import ipaddress
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
from cryptography.hazmat.primitives.padding import PKCS7
from readonly_router import Reader,IV

WISP_FIELDS=('ssid','security','wpapsk_type','wpapsk_crypto','wpapsk_key','wifi_chkHz','mac','handset')
BACKUP_SHA256='f508d621dac0eb3035fddba344a0c352c4ffe68de3ee03a692f814905aa83701'

def wisp_payload(before):
    if before.get('wl_mode') not in ('apclient','wisp'):raise ValueError('Unexpected initial Wi-Fi mode')
    if any(not isinstance(before.get(key),str) for key in WISP_FIELDS):raise ValueError('Missing upstream Wi-Fi setting')
    return {'wl_mode':'wisp',**{key:before[key] for key in WISP_FIELDS}}

def lan_payload(before):
    network=ipaddress.ip_network('192.168.30.0/24')
    first,last=map(ipaddress.ip_address,('192.168.30.100','192.168.30.200'))
    if first<=ipaddress.ip_address('192.168.30.66')<=last:raise ValueError('DHCP conflicts with robot static address')
    if first not in network or last not in network:raise ValueError('DHCP pool outside control subnet')
    return {'lanIp':'192.168.30.1','lanMask':'255.255.255.0','dhcpEn':'1','startIp':str(first),'endIp':str(last),
            'leaseTime':str(before['leaseTime']),'lanDnsAuto':str(before['lanDnsAuto']),
            'lanDns1':str(before['lanDns1']),'lanDns2':str(before['lanDns2'])}

def encrypted_form(payload,key):
    data=urllib.parse.urlencode(payload).encode('utf-8');padder=PKCS7(128).padder()
    padded=padder.update(data)+padder.finalize();encryptor=Cipher(algorithms.AES(key),modes.CBC(IV)).encryptor()
    return base64.b64encode(encryptor.update(padded)+encryptor.finalize())

class ApplySession(Reader):
    def __init__(self,origin,apply_enabled=False):super().__init__(origin);self.apply_enabled=apply_enabled

    def json_read(self,path):return self.decode(self.request(path)[0])

    def submit(self,path,payload):
        if not self.apply_enabled:raise RuntimeError('Network writes require explicit --apply')
        if path not in ('/goform/WifiExtraSet','/goform/AdvSetLanip'):raise ValueError('Unapproved write endpoint')
        data=encrypted_form(payload,self.key)
        request=urllib.request.Request(self.origin+path,data=data,headers={'Origin':self.origin,'Referer':self.origin+'/main.html',
            'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8','X-Requested-With':'XMLHttpRequest'})
        # No automatic retry: a timeout may mean the router is already rebooting.
        with self.opener.open(request,timeout=8) as response:result=self.decode(response.read())
        accepted=('0','1') if path=='/goform/WifiExtraSet' else ('0',)
        if str(result.get('errCode')) not in accepted:raise RuntimeError('Router rejected configuration; errCode='+str(result.get('errCode')))
        return {'accepted':True}

    def restore_backup(self,backup):
        if not self.apply_enabled:raise RuntimeError('Rollback writes require explicit --apply')
        if hashlib.sha256(backup).hexdigest()!=BACKUP_SHA256:raise ValueError('Original backup checksum differs')
        boundary='----NorcoRouterRollbackBoundary'
        data=(('--'+boundary+'\r\nContent-Disposition: form-data; name="filename"; filename="RouterCfm.cfg"\r\n'
               'Content-Type: application/octet-stream\r\n\r\n').encode()+backup+('\r\n--'+boundary+'--\r\n').encode())
        request=urllib.request.Request(self.origin+'/cgi-bin/UploadCfg',data=data,headers={
            'Referer':self.origin+'/system_backup.html','Origin':self.origin,'Content-Type':'multipart/form-data; boundary='+boundary})
        with self.opener.open(request,timeout=12) as response:
            response.read()
            if 'system_backup.html?1' in response.url:raise RuntimeError('Router rejected original configuration backup')
        return {'rollback_upload_completed':True}

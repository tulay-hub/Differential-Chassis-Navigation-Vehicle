import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from car_base.model import load_config
from car_base.web_server import WebApp,Server,password_record
from car_base.network_status import DEFAULT_PATH
from car_base.api_client import CarClient,ApiError
from car_base.api_contract import openapi_document


class PublicApiTests(unittest.TestCase):
    def setUp(self):
        self.app=WebApp(load_config(DEFAULT_PATH.parent/'base_controller.json'),password_record('api-test-only'))
        self.server=Server(('127.0.0.1',0),self.app)
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port);self.connections=[]

    def tearDown(self):
        self.app.stopped.set()
        for connection,response in self.connections:response.close();connection.close()
        self.server.shutdown();self.server.server_close();self.worker.join(timeout=2)

    def call(self,path,value=None,cookie=''):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        connection.request('GET' if value is None else 'POST',path,None if value is None else json.dumps(value),
                           {'Content-Type':'application/json','Cookie':cookie})
        response=connection.getresponse();body=json.loads(response.read());status=response.status
        cookie=response.getheader('Set-Cookie','').split(';',1)[0];connection.close()
        return status,body,cookie

    def login(self):
        status,value,cookie=self.call('/api/v1/login',{'username':'norco','password':'api-test-only'})
        self.assertEqual(status,200);return value,cookie

    def stream(self,cookie):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        connection.request('GET','/api/v1/events',headers={'Cookie':cookie});response=connection.getresponse()
        self.connections.append((connection,response));return response

    def test_public_reads_are_authenticated_and_describe_actual_navigation(self):
        for path in ('status','health','capabilities','network','events','openapi.json'):
            self.assertEqual(self.call('/api/v1/'+path)[0],401)
        client=CarClient(self.url);client.login('norco','api-test-only')
        navigation=client.capabilities()['navigation']
        self.assertEqual(navigation['web_goal_mode'],'nav2_map_frame')
        self.assertEqual(navigation['coordinate_frame'],'map')
        self.assertEqual(navigation['legacy_point_control']['coordinate_frame'],'wheel_odometry_local')
        self.assertFalse(navigation['obstacle_avoidance'])
        self.assertEqual(client.health()['level'],'degraded')
        self.assertIn('server_time_ms',client.status())
        self.assertIsNone(self.app.lease);client.close()

    def test_write_alias_uses_existing_csrf_and_control_handler(self):
        value,cookie=self.login()
        with patch.object(self.app,'operation',return_value={'checked':True}) as operation:
            self.assertEqual(self.call('/api/v1/control/stop',{'csrf':'wrong'},cookie)[0],403)
            operation.assert_not_called()
            self.assertEqual(self.call('/api/v1/control/stop',{'csrf':value['csrf']},cookie)[0],200)
            self.assertEqual(operation.call_args.args[1: ],('stop',{}))

    def test_sse_limits_and_other_reads_remain_available(self):
        credentials=[self.login() for _ in range(5)]
        for value,cookie in credentials[:4]:
            response=self.stream(cookie);self.assertEqual(response.status,200)
            self.assertEqual(response.readline(),b'retry: 2000\n');response.readline()
            self.assertEqual(response.readline(),b'event: status\n')
            message=json.loads(response.readline().decode().removeprefix('data: '))
            self.assertIn('sent_at_ms',message);self.assertNotIn('metadata',message)
        self.assertEqual(self.stream(credentials[4][1]).status,429)
        self.assertEqual(self.call('/api/v1/health',cookie=credentials[0][1])[0],200)
        self.assertIsNone(self.app.lease)
        self.call('/api/v1/logout',{'csrf':credentials[0][0]['csrf']},credentials[0][1])
        deadline=time.monotonic()+1
        while len(self.app.stream_sessions)>3 and time.monotonic()<deadline:time.sleep(.02)
        self.assertEqual(len(self.app.stream_sessions),3)

    def test_client_lost_command_response_consumes_local_token(self):
        client=CarClient(self.url);client.lease='lease';client.token='one-use'
        with patch.object(client,'request',side_effect=TimeoutError('reply lost')) as request:
            with self.assertRaises(TimeoutError):client.command('forward',.02,.08,.12,.4)
            with self.assertRaises(ValueError):client.command('forward',.02,.08,.12,.4)
            self.assertEqual(request.call_count,1)

    def test_openapi_documents_all_control_operations(self):
        document=openapi_document();json.dumps(document,allow_nan=False)
        self.assertEqual(document['openapi'],'3.0.3')
        for op in ('acquire','command','point_start','point_heartbeat','release','stop','estop','reset'):
            self.assertIn('/api/v1/control/'+op,document['paths'])
        self.assertEqual(document['paths']['/api/v1/login']['post']['security'],[])
        self.assertTrue(document['paths']['/api/v1/control/command']['post']['security'])


if __name__=='__main__':unittest.main()

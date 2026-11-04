from setuptools import setup
setup(name='h7_web_gateway',version='0.1.0',packages=['h7_web_gateway'],
 data_files=[('share/ament_index/resource_index/packages',['resource/h7_web_gateway']),('share/h7_web_gateway',['package.xml']),
             ('share/h7_web_gateway/config',['config/navigation_position_only.xml'])],
 install_requires=['setuptools'],zip_safe=True,entry_points={'console_scripts':['gateway = h7_web_gateway.main:main']})

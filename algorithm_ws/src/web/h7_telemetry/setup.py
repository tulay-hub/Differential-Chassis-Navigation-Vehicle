from setuptools import setup
setup(name='h7_telemetry',version='0.1.0',packages=['h7_telemetry'],
 data_files=[('share/ament_index/resource_index/packages',['resource/h7_telemetry']),('share/h7_telemetry',['package.xml'])],
 install_requires=['setuptools'],zip_safe=True,entry_points={'console_scripts':['view = h7_telemetry.view:main']})

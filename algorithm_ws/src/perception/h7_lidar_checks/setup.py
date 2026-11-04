from setuptools import setup
setup(name='h7_lidar_checks',version='0.1.0',packages=['h7_lidar_checks'],
 data_files=[('share/ament_index/resource_index/packages',['resource/h7_lidar_checks']),('share/h7_lidar_checks',['package.xml'])],
 install_requires=['setuptools'],zip_safe=True,entry_points={'console_scripts':['preflight = h7_lidar_checks.checks:preflight_main', 'verify = h7_lidar_checks.checks:verify_main']})

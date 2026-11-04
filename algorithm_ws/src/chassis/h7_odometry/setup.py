from setuptools import setup
setup(name='h7_odometry',version='0.1.0',packages=['h7_odometry'],data_files=[('share/ament_index/resource_index/packages',['resource/h7_odometry']),('share/h7_odometry',['package.xml'])],entry_points={'console_scripts':['raw_encoder = h7_odometry.raw_encoder:main']})

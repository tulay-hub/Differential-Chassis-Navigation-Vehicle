#!/usr/bin/python3
"""Generate RViz display presets without touching TF, sensor or motion settings."""
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]


def orbit(name='3D surround', distance=10, target='base_footprint'):
    return {'Class': 'rviz_default_plugins/Orbit', 'Name': name, 'Distance': distance,
        'Focal Point': {'X': 0, 'Y': 0, 'Z': .45}, 'Pitch': .95, 'Yaw': .8,
        'Near Clip Distance': .03, 'Target Frame': target, 'Invert Z Axis': False,
        'Focal Shape Size': .05, 'Focal Shape Fixed Size': True}


def top(name='Top view', scale=65, target='base_footprint'):
    return {'Class': 'rviz_default_plugins/TopDownOrtho', 'Name': name, 'Angle': 0,
        'Scale': scale, 'X': 0, 'Y': 0, 'Near Clip Distance': .03, 'Target Frame': target}


def cloud(suffix, height=False):
    return {'Class': 'rviz_default_plugins/PointCloud2',
        'Name': ('Front-left 116' if suffix=='116' else 'Rear-right 197')+
                (' - height' if height else ' - orange' if suffix=='116' else ' - cyan'),
        'Enabled': True, 'Value': True, 'Alpha': .9,
        'Topic': {'Value': '/livox/points_'+suffix, 'Depth': 5,
            'History Policy': 'Keep Last', 'Reliability Policy': 'Best Effort',
            'Durability Policy': 'Volatile', 'Filter size': 5},
        'Position Transformer': 'XYZ', 'Color Transformer': 'AxisColor' if height else 'FlatColor',
        'Color': '255; 156; 66' if suffix=='116' else '54; 217; 237',
        'Style': 'Points', 'Size (Pixels)': 2, 'Size (m)': .015,
        'Decay Time': .15, 'Selectable': True, 'Use Fixed Frame': True,
        'Axis': 'Z', 'Autocompute Value Bounds': {'Value': False, 'Min Value': 0, 'Max Value': 2},
        'Use rainbow': True, 'Invert Rainbow': False}


def configuration(mode):
    is_align = mode=='alignment'
    fixed = 'odom' if mode=='odom' else 'base_footprint'
    displays = [
        {'Class': 'rviz_default_plugins/Grid', 'Name': 'Ground grid - 0.5 m',
         'Enabled': True, 'Value': True, 'Alpha': .3, 'Cell Size': .5,
         'Plane Cell Count': 40, 'Plane': 'XY', 'Normal Cell Count': 0,
         'Reference Frame': '<Fixed Frame>', 'Color': '90; 110; 130',
         'Line Style': {'Value': 'Lines', 'Line Width': .01},
         'Offset': {'X': 0, 'Y': 0, 'Z': -.01}},
        {'Class': 'rviz_default_plugins/Marker', 'Name': 'Chassis rectangle',
         'Enabled': True, 'Value': True,
         'Topic': {'Value': '/chassis/outline', 'Depth': 1,
             'History Policy': 'Keep Last', 'Reliability Policy': 'Reliable',
             'Durability Policy': 'Transient Local'}},
        cloud('116', mode=='height'), cloud('197', mode=='height'),
        {'Class': 'rviz_default_plugins/Axes', 'Name': 'Base: X forward / Y left / Z up',
         'Enabled': True, 'Value': True, 'Length': .55, 'Radius': .015,
         'Reference Frame': 'base_footprint'}]
    for frame in ('lidar_front_left_scan','lidar_rear_right_scan'):
        displays.append({'Class': 'rviz_default_plugins/Axes', 'Name': frame,
            'Enabled': is_align, 'Value': is_align, 'Length': .22, 'Radius': .008,
            'Reference Frame': frame})
    displays.append({'Class': 'rviz_default_plugins/TF', 'Name': 'TF diagnostics - optional',
        'Enabled': is_align, 'Value': is_align, 'Frame Timeout': 15, 'Marker Scale': .25,
        'Show Names': is_align, 'Show Axes': False, 'Show Arrows': False,
        'Frames': {'All Enabled': False, **{f:{'Value':True} for f in
            ('base_footprint','lidar_front_left_scan','lidar_rear_right_scan')}},
        'Update Interval': .1})
    current = orbit() if mode in ('height','odom') else top(scale=140 if is_align else 40)
    current['Name']='Current View'
    return {'Panels':[
        {'Class':'rviz_common/Displays','Name':'Displays', 'Help Height':60,
         'Property Tree Widget':{'Expanded':['/Global Options1','/Status1'], 'Splitter Ratio':.5}},
        {'Class':'rviz_common/Views','Name':'Views','Expanded':['/Current View1'],'Splitter Ratio':.5}],
        'Visualization Manager':{'Class':'', 'Name':'root', 'Enabled':True, 'Value':True,
            'Global Options':{'Background Color':'18; 25; 35','Fixed Frame':fixed,'Frame Rate':20},
            'Displays':displays,
            'Tools':[{'Class':'rviz_default_plugins/'+c} for c in
                     ('MoveCamera','Select','FocusCamera','Measure')],
            'Views':{'Current':current, 'Saved':[top('Overview - top',40),
                top('Near chassis - top',140), orbit('Surround - 3D',10),
                orbit('World origin - 3D',12,'<Fixed Frame>')]}},
        'Window Geometry':{'Width':980,'Height':680,'X':10,'Y':30,
            'Hide Left Dock':False,'Hide Right Dock':True,
            'Displays':{'collapsed':False},'Views':{'collapsed':False}}}


def main():
    output=ROOT/'config/rviz'
    output.mkdir(parents=True,exist_ok=True)
    for mode in ('overview','alignment','height','odom'):
        path=output/('lidar_'+mode+'.rviz')
        path.write_text(yaml.safe_dump(configuration(mode),sort_keys=False,allow_unicode=True))
        print(path)


if __name__=='__main__':
    main()

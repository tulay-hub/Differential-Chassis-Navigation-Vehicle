"""Render captured sensor data, not a screenshot or simulated sensor image."""
from pathlib import Path
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager

root = Path(__file__).resolve().parent
font = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
font_manager.fontManager.addfont(font)
plt.rcParams.update({'font.family': font_manager.FontProperties(fname=font).get_name(),
    'axes.unicode_minus': False, 'figure.facecolor': '#111923', 'axes.facecolor': '#152231',
    'text.color': '#e0e8f0', 'axes.labelcolor': '#d4dfea', 'xtick.color': '#a8bbce',
    'ytick.color': '#a8bbce', 'axes.edgecolor': '#44576a', 'font.size': 11})
clouds = np.load(root/'clouds.npz')
metadata = json.loads((root/'capture.json').read_text())
fig, axes = plt.subplots(1,3,figsize=(18,6),layout='constrained')
colors = {'116':'#ff9c42','197':'#36d9ed'}
names = {'116':'左前 116','197':'右后 197'}
for suffix in ('116','197'):
    xyz=clouds[suffix]
    # Display-only thinning and height slices; original capture is retained.
    relevant=xyz[(np.abs(xyz[:,:2])<9).all(axis=1) & (xyz[:,2]>.12) & (xyz[:,2]<1.8)]
    points=relevant[::max(1,len(relevant)//50000)]
    axes[0].scatter(points[:,0],points[:,1],s=.35,c=colors[suffix],alpha=.5,
                    rasterized=True,label=names[suffix])
    axes[1].scatter(points[:,0],points[:,1],s=1,c=colors[suffix],alpha=.6,rasterized=True)
    section=xyz[(np.abs(xyz[:,1])<.25)&(np.abs(xyz[:,0])<8)]
    section=section[::max(1,len(section)//20000)]
    axes[2].scatter(section[:,0],section[:,2],s=1,c=colors[suffix],alpha=.5,rasterized=True)
    t=metadata['devices'][suffix]['xyz_m']
    for ax in axes[:2]:
        ax.scatter(t[0],t[1],marker='D',s=40,c=colors[suffix],edgecolors='white',zorder=10)
    axes[1].annotate(names[suffix],xy=t[:2],xytext=(t[0]+.4,t[1]+(.4 if suffix=='116' else -.5)),
                     color=colors[suffix],arrowprops={'arrowstyle':'-','color':colors[suffix]})
    axes[2].scatter(t[0],t[2],marker='D',s=35,c=colors[suffix],edgecolors='white',zorder=10)
axes[0].set(xlim=(-8,8),ylim=(-8,8),xlabel='X 前向 / m',ylabel='Y 左向 / m',
            title='实际点云俯视 · 高度 0.12–1.8 m')
axes[1].set(xlim=(-2.5,2.5),ylim=(-2.5,2.5),xlabel='X 前向 / m',ylabel='Y 左向 / m',
            title='近车重叠与遮挡检查 · ±2.5 m')
axes[2].set(xlim=(-8,8),ylim=(-.5,3),xlabel='X 前向 / m',ylabel='Z 高度 / m',
            title='中线侧视 · |Y| < 0.25 m')
for ax in axes:
    ax.grid(color='#627487',alpha=.22,lw=.6)
    ax.set_aspect('equal',adjustable='box')
    ax.scatter(0,0,s=30,color='white',marker='+',zorder=20)
for ax in axes[:2]:
    ax.annotate('',xy=(.8,0),xytext=(0,0),arrowprops={'arrowstyle':'->','color':'#e5eef7','lw':2})
axes[0].legend(loc='upper right',facecolor='#1a2a39',edgecolor='#44576a',markerscale=7)
fig.suptitle('双 MID360 实际数据检查  |  车体坐标 base_footprint  |  '+metadata['captured_at'],fontsize=15)
fig.savefig(root/'real_cloud_views.png',dpi=160)
print(root/'real_cloud_views.png')

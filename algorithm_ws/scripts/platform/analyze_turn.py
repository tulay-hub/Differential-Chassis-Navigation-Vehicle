#!/usr/bin/env python3
"""Analyze recorded turns; ICP is an internal cross-check, not ground truth."""
import json,math,sys
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
p=Path(sys.argv[1]);z=np.load(p/'capture.npz');o=z['odom'];s=z['scan'];ranges=z['ranges']
def wrap(x):return np.arctan2(np.sin(x),np.cos(x))
def rot(a):return np.array([[np.cos(a),-np.sin(a)],[np.sin(a),np.cos(a)]])
result={'recording':str(p),'odom_yaw_span_deg':float(np.degrees(np.ptp(np.unwrap(o[:,4]))))}
a=z['tf_map'];jumps=[]
if len(a)>1:
 d=np.diff(a,axis=0);angles=wrap(d[:,4]);dist=np.linalg.norm(d[:,2:4],axis=1)
 for i in np.argsort(abs(angles))[-5:][::-1]:
  t=a[i+1,1];j=int(np.argmin(abs(o[:,1]-t)))
  jumps.append({'receive_s':float(a[i+1,0]),'stamp':float(t),'yaw_step_deg':float(np.degrees(angles[i])),'position_step_m':float(dist[i]),'odom_wz':float(o[j,6]),'odom_vx':float(o[j,5])})
result['map_odom_largest_yaw_steps']=jumps
static=json.loads((p/'static_tf.json').read_text());imu_summary={}
by_child={t['child']:t for t in static}
def mount_rotation(child,seen=None):
 if child=='base_footprint':return np.eye(3)
 seen=set() if seen is None else seen
 if child in seen or child not in by_child:return None
 seen.add(child);tr=by_child[child];parent=mount_rotation(tr['parent'],seen)
 if parent is None:return None
 x,y,z,w=tr['quaternion']
 R=np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],[2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],[2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])
 return parent@R
for sid,frame in [(116,'lidar_front_left_scan'),(197,'lidar_rear_right_scan')]:
 a=z[f'imu_{sid}'];mount=mount_rotation(frame)
 if not len(a) or mount is None:continue
 rz=mount[2]
 v=a[:,2:5]@rz;t=a[:,1];mask=(t>=o[0,1])&(t<=o[-1,1]);t=t[mask];v=v[mask]
 wz=np.interp(t,o[:,1],o[:,6]);vx=np.interp(t,o[:,1],o[:,5]);still=(abs(wz)<.003)&(abs(vx)<.005)
 bias=float(np.median(v[still])) if still.sum()>100 else None
 imu_summary[str(sid)]={'stationary_samples':int(still.sum()),'estimated_bias_rad_s':bias}
 if bias is not None:
  corrected=v-bias
  imu_summary[str(sid)].update(gyro_yaw_delta_deg=float(np.degrees(np.trapz(corrected,t))),encoder_integral_same_window_deg=float(np.degrees(np.trapz(wz,t))),residual_rate_p95_rad_s=float(np.percentile(abs(corrected-wz),95)))
result['imu_comparison']=imu_summary
pairs=[]
def points(i):
 r=ranges[i];theta=s[i,2]+np.arange(len(r))*s[i,3];m=np.isfinite(r)&(r>=.5)&(r<=6)
 return np.column_stack((r[m]*np.cos(theta[m]),r[m]*np.sin(theta[m])))
last=-1e9
for i,row in enumerate(s):
 if row[1]-last<.8:continue
 j=int(np.searchsorted(s[:,1],row[1]+.65))
 if j>=len(s):continue
 ta,tb=row[1],s[j,1];ya,yb=np.interp([ta,tb],o[:,1],np.unwrap(o[:,4]));dy=yb-ya
 if abs(dy)<.035 or abs(dy)>.6:continue
 pa=points(i);pb=points(j)
 if min(len(pa),len(pb))<80:continue
 xa,xb=np.interp([ta,tb],o[:,1],o[:,2]);ya_pos,yb_pos=np.interp([ta,tb],o[:,1],o[:,3]);R=rot(dy);T=rot(-ya)@np.array([xb-xa,yb_pos-ya_pos]);tree=cKDTree(pa)
 for _ in range(35):
  transformed=pb@R.T+T;dist,ix=tree.query(transformed);valid=dist<.25
  if valid.sum()<60:break
  cutoff=min(.25,float(np.percentile(dist[valid],80)));valid=dist<cutoff
  a=transformed[valid];b=pa[ix[valid]];ca=a.mean(axis=0);cb=b.mean(axis=0);u,_,vt=np.linalg.svd((a-ca).T@(b-cb));delta=vt.T@u.T
  if np.linalg.det(delta)<0:vt[-1]*=-1;delta=vt.T@u.T
  shift=cb-delta@ca;R=delta@R;T=delta@T+shift
  if np.linalg.norm(shift)<1e-5 and abs(math.atan2(delta[1,0],delta[0,0]))<1e-5:break
 final_dist,_=tree.query(pb@R.T+T);support=float(np.mean(final_dist<.15));icp=math.atan2(R[1,0],R[0,0])
 pairs.append({'scan_time':float(ta),'dt_s':float(tb-ta),'encoder_deg':float(np.degrees(dy)),'icp_deg':math.degrees(icp),'difference_deg':float(np.degrees(wrap(icp-dy))),'support_fraction_15cm':support,'residual_median_m':float(np.median(final_dist))});last=ta
result['scan_registration_pairs']=pairs
result['note']='IMU biases estimated from encoder-still intervals. ICP initialized by odometry and scene-dependent; neither is external ground truth. Replay starts a fresh map and does not reconstruct prior online graph.'
(p/'turn_analysis.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))

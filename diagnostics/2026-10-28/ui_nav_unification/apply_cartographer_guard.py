"""Scoped follow-up for external Cartographer mode-switch interlock."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import sys
import time

FILES=('car_base/h7_gateway_runtime.py','docs/ui_navigation_workspace_20261029.md')


def main():
    p=argparse.ArgumentParser();p.add_argument('--stage',required=True);p.add_argument('--helpers',required=True);p.add_argument('--helpers-sha256',required=True);p.add_argument('--apply',action='store_true');args=p.parse_args()
    stage=Path(args.stage);source=Path(args.helpers)
    if hashlib.sha256(source.read_bytes()).hexdigest()!=args.helpers_sha256:raise RuntimeError('验收助手哈希不符')
    spec=importlib.util.spec_from_file_location('approved_helpers',source);h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
    sys.path.insert(0,str(h.ROOT));manifest=json.loads((stage/'guard_patch_manifest.json').read_text())
    if set(manifest['files'])!=set(FILES):raise RuntimeError('补丁文件范围不符')
    for name in FILES:
        target=h.ROOT/name;data=(stage/Path(name).name).read_bytes();entry=manifest['files'][name]
        if target.is_symlink() or h.digest(target)!=entry['before'] or hashlib.sha256(data).hexdigest()!=entry['after']:
            raise RuntimeError('补丁文件哈希冲突：'+name)
        if name.endswith('.py'):ast.parse(data)
    before={u:h.service_state(u) for u in h.PRESERVE+h.RESTART};base=h.parked()
    if any(v.get('ActiveState')!='active' for v in before.values()):raise RuntimeError('原服务状态异常')
    state=h.gateway().call('status');activity=h.gateway().call('activity')
    if activity.get('active_job') or activity.get('operation_job') or activity.get('unresolved') or any(state.get('managed_processes',{}).values()):
        raise RuntimeError('网关不是空闲状态')
    protected=h.external_processes();data_before=h.data_snapshot();h.emit('guard_precheck_passed',base=base)
    if not args.apply:return
    backup=h.ROOT/'logs/source_backups'/('cartographer_mode_guard_'+time.strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True,exist_ok=False,mode=0o700)
    modes={};applied=[];mutated=False
    for name in FILES:
        target=h.ROOT/name;previous=backup/name;previous.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,previous);modes[name]=stat.S_IMODE(target.stat().st_mode)
    (backup/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    try:
        h.parked();mutated=True;h.systemctl('stop','h7-web-gateway.service')
        for name in FILES:h.atomic_write(h.ROOT/name,(stage/Path(name).name).read_bytes(),modes[name]);applied.append(name)
        h.systemctl('start','h7-web-gateway.service')
        def ready():
            value=h.gateway().call('status')
            return value if value.get('readiness',{}).get('velocity_bridge_ready') else None
        state=h.wait_for(ready,20)
        if state.get('active_job') or state.get('operation_job') or any(state.get('managed_processes',{}).values()):raise RuntimeError('补丁启动后网关意外接管任务')
        after={u:h.service_state(u) for u in h.PRESERVE+h.RESTART}
        for unit in h.PRESERVE+('car-web-controller.service',):
            if after[unit]!=before[unit]:raise RuntimeError('应保留服务发生变化：'+unit)
        current=h.external_processes()
        for pid,identity in protected.items():
            if current.get(pid)!=identity:raise RuntimeError('外部 ROS 进程发生变化：'+pid)
        if h.data_snapshot()!=data_before:raise RuntimeError('地图数据发生变化')
        for name in FILES:
            if h.digest(h.ROOT/name)!=manifest['files'][name]['after']:raise RuntimeError('补丁安装后哈希不符：'+name)
        from car_base.h7_gateway_runtime import GatewayRuntime,CARTOGRAPHER_NODES
        from car_base.navigation_data import NavigationCache
        snapshot=NavigationCache().snapshot();message=None
        try:GatewayRuntime._no_foreign_nodes(None,snapshot,CARTOGRAPHER_NODES)
        except ValueError as error:message=str(error)
        if not message or 'h7_cartographer' not in message:raise RuntimeError('当前实流节点未匹配 Cartographer 互锁')
        result={'backup':str(backup),'files':manifest['files'],'services':after,'base':h.parked(),
                'live_node_interlock_rejection':message,'existing_processes_preserved':True,
                'web_service_restarted':False,'maps_unchanged':True,'motion_commands_sent':False}
        (backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');h.emit('guard_patch_verified',**result)
    except Exception as error:
        failures=[]
        if mutated:
            try:h.systemctl('stop','h7-web-gateway.service')
            except Exception as e:failures.append(str(e))
            for name in reversed(applied):
                try:
                    if h.digest(h.ROOT/name)!=manifest['files'][name]['after']:raise RuntimeError('出现并发文件修改：'+name)
                    h.atomic_write(h.ROOT/name,(backup/name).read_bytes(),modes[name])
                except Exception as e:failures.append(str(e))
            try:h.systemctl('start','h7-web-gateway.service')
            except Exception as e:failures.append(str(e))
        h.emit('guard_patch_failed',error=str(error),backup=str(backup),rollback_errors=failures);raise


if __name__=='__main__':main()

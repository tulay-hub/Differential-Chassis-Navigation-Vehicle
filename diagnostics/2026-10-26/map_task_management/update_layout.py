from pathlib import Path
import re
import shutil

ROOT=Path(__file__).resolve().parents[3];folder=Path(__file__).resolve().parent
p=ROOT/'web/index.html';s=p.read_text()
before=folder/'before';before.mkdir(exist_ok=True)
for name in ['index.html','console.js','navigation.js','style.css']:
    target=before/name
    if not target.exists():shutil.copy2(ROOT/'web'/name,target)
start=s.index('    <section id="navigationPanel"');end=s.index('    <section id="diagnosticsPanel"',start)
live=s[start:end]
live=live.replace('<section id="navigationPanel" data-workspace-panel="navigation" class="hidden">','<section id="realMapWorkspace" class="driver-real-map">')
live=live.replace('<div class="navigation-layout">','<div class="driver-map-layout">')
live,count=re.subn(r'          <section class="card"><div class="card-title"><div><h2>地图位姿.*?</section>\n','',live,flags=re.S)
assert count==1
live=live.replace('<button id="navFitMap" type="button">显示全图</button>',
'''<div class="map-workflow-actions"><button id="startMapping" type="button">实时建图</button><button id="saveMap" type="button">保存地图</button><button id="openMap" type="button">打开地图</button><select id="mapRenderMode" aria-label="地图显示方式"><option value="map">栅格地图</option><option value="cloud">三维点云</option></select><button id="navFitMap" type="button">全图 / 重置</button></div>''')
live=live.replace('<div class="navigation-layers">','''<div id="saveMapPanel" class="map-inline-form hidden"><label>地图名称<input id="saveMapName" maxlength="80" value="车间地图"></label><button id="confirmSaveMap" class="primary" type="button">保存副本</button><button id="cancelSaveMap" type="button">取消</button></div>
          <div id="openMapPanel" class="map-inline-form hidden"><label>已保存地图<select id="driveMapSelect"></select></label><button id="confirmOpenMap" class="primary" type="button">打开查看</button><button id="returnLiveMap" type="button">返回实时地图</button><button id="cancelOpenMap" type="button">关闭</button></div>
          <div class="navigation-layers">''')
live=live.replace('雷达扫描','二维扫描').replace('点击读坐标 · 拖动平移 · 滚轮缩放','地图：点击读坐标 / 拖动平移；点云：拖动旋转 / 滚轮缩放')
live=live.replace('<div class="map-status"><span id="navMapVersion">','<p id="navPoseAge" class="navigation-note">等待地图位姿</p><div class="map-status"><span id="navMapVersion">')
manager='''    <section id="navigationPanel" data-workspace-panel="navigation" class="hidden">
      <div class="workspace-manager-head card"><div><h2>地图与任务管理</h2><p>打开保存的地图，编辑栅格、命名点位与任务草稿。</p></div><div class="manager-catalog"><label>地图<select id="managedMapSelect"></select></label><button id="refreshMapCatalog" type="button">刷新列表</button><button id="viewManagedOnDrive" type="button">在驾驶页打开</button></div></div>
      <div class="map-manager-grid">
        <section class="card manager-editor"><div class="card-title"><div><h2 id="managedMapTitle">选择一张保存地图</h2><p id="managedMapMeta">在驾驶页保存当前地图后，即可在这里编辑。</p></div><a id="managedMapExport" class="panel-link" download="map-workspace.zip">导出 PNG / YAML</a></div>
          <div class="map-edit-toolbar"><label>工具<select id="mapEditTool"><option value="pan">查看 / 平移</option><option value="point">选取任务点</option><option value="occupied">画障碍</option><option value="free">擦除障碍</option><option value="unknown">标为未知</option></select></label><label>画笔半径 m<input id="mapBrushRadius" type="number" value="0.15" min="0.01" max="1" step="0.05"></label><button id="undoMapStroke" type="button">撤销一笔</button><button id="commitMapEdits" class="primary" type="button">保存编辑</button><button id="fitManagedMap" type="button">显示全图</button></div>
          <div class="manager-canvas-wrap"><canvas id="managerMap" aria-label="地图编辑器与任务点"></canvas><p id="managerMapEmpty">尚未打开保存地图</p></div>
          <div class="map-status"><span id="managerCursor">选择“选取任务点”，再点击地图填写坐标</span><span id="pendingMapEdits">0 笔未保存</span></div>
          <p class="navigation-note">编辑保存为新版本，旧版保留；这不会切换机器人定位地图，也不会立即改变导航约束。</p>
          <div class="map-inline-form"><label>地图名称<input id="managedMapName" maxlength="80"></label><button id="renameManagedMap" type="button">重命名</button></div>
        </section>
        <aside class="manager-side">
          <section class="card"><div class="card-title"><div><h2>任务点</h2><p>地图点击取坐标，也可手动填写。</p></div><button id="newWaypoint" type="button">新点位</button></div>
            <form id="waypointForm" class="manager-form"><label>点位名称<input id="waypointName" maxlength="80" required></label><label>类型<select id="waypointKind"><option value="navigation">导航点</option><option value="station">工作站</option><option value="charge">充电点</option></select></label><label>X / m<input id="waypointX" type="number" step="0.001" required></label><label>Y / m<input id="waypointY" type="number" step="0.001" required></label><label>朝向 / °<input id="waypointYaw" type="number" min="-180" max="180" step="1" placeholder="留空：只到位置"></label><button class="primary" type="submit">保存点位</button></form>
            <div id="waypointList" class="manager-list">暂无点位</div>
          </section>
          <section class="card"><div class="card-title"><div><h2>任务草稿</h2><p>从点位列表加入步骤，再调整顺序。</p></div><button id="newMapTask" type="button">新任务</button></div>
            <form id="mapTaskForm" class="manager-form"><label>任务名称<input id="mapTaskName" maxlength="80" required></label><label>循环次数<input id="mapTaskLoops" type="number" min="0" max="20" value="1" required></label><div id="mapTaskSteps" class="manager-steps">尚未加入点位</div><button class="primary" type="submit">保存任务草稿</button></form>
            <p class="navigation-note">0 次表示持续循环的任务定义；当前仅编辑草稿，不会执行地图导航。</p><div id="mapTaskList" class="manager-list">暂无任务</div>
          </section>
        </aside>
      </div>
    </section>
'''
s=s[:start]+manager+s[end:]
s=s.replace('aria-controls="navigationPanel" title="地图与定位"','aria-controls="navigationPanel" title="地图与任务管理"').replace('地图与定位<small aria-hidden="true">MAP &amp; LOCALIZATION','地图与任务管理<small aria-hidden="true">MAP &amp; TASKS')
metrics='''    <div id="mapMetrics" class="metrics map-pose-metrics">
      <article><span class="metric-icon">X</span><div><small>地图 X 位置</small><b id="navPoseX">--</b></div></article><article><span class="metric-icon">Y</span><div><small>地图 Y 位置</small><b id="navPoseY">--</b></div></article><article><span class="metric-icon">↗</span><div><small>地图朝向</small><b id="navPoseYaw">--</b></div></article><article><span class="metric-icon">▦</span><div><small>地图分辨率</small><b id="navMapResolution">--</b></div></article>
    </div>
'''
assert s.count('<div class="metrics">')==1
s=s.replace('    <div class="metrics">',metrics+'    <div id="encoderMetrics" class="metrics hidden">',1)
old='    <div class="workspace">\n      <section class="map-card card">'
assert s.count(old)==1
s=s.replace(old,'''    <div class="map-mode-bar"><label>驾驶地图<select id="driveMapSource"><option value="ros">真实地图 / 点云</option><option value="encoder">编码器里程计 · 检修</option></select></label><span id="driveMapModeHint">真实地图和地图位姿；保存副本可在左侧管理页编辑。</span></div>
    <div class="workspace"><div class="map-workspace">
'''+live+'      <section id="encoderMapWorkspace" class="map-card card hidden">')
anchor='      </section>\n      <aside class="controls">';assert s.count(anchor)==1
s=s.replace(anchor,'      </section></div>\n      <aside class="controls">',1)
s=s.replace('“地图与定位”提供真实ROS地图只读查看；驾驶页选点仍使用编码器局部坐标，两套目标坐标不能混用。','驾驶页显示真实地图与点云；编码器检修视图的选点仍使用局部坐标，不能直接填写地图坐标。')
s=s.replace('<script src="./navigation.js"></script>','<script src="./navigation.js"></script><script src="./map_manager.js"></script>')
ids=re.findall(r'\bid="([^"]+)"',s);assert len(ids)==len(set(ids))
p.write_text(s)
print('Moved real-map workspace into Drive and created Map & Task Management; unique IDs:',len(ids))

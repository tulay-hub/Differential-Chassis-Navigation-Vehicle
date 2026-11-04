from pathlib import Path
root=Path(__file__).resolve().parents[3]
p=root/'web/index.html';s=p.read_text().replace('<html lang="zh-CN">','<html lang="zh-CN" data-theme="dark">')
mark='''<svg class="brand-mark" viewBox="0 0 40 40" fill="none" aria-hidden="true"><path d="M12 10v20h18M19 10v13h11M26 10v6h4"/><circle cx="12" cy="10" r="2"/><circle cx="19" cy="10" r="2"/><circle cx="26" cy="10" r="2"/></svg>'''
s=s.replace('<span class="logo" aria-label="灵心tulay 标识">灵</span>','<span class="logo" aria-label="灵心tulay 标识">'+mark+'</span>')
s=s.replace('<span>灵心tulay <small>MOBILE ROBOT</small></span>','<span>灵心tulay <small>LINKERBOT · MOBILE ROBOT</small></span>')
s=s.replace('<small>移动机器人控制台</small>','<small>LINKERBOT · ROBOT CONTROL</small>')
s=s.replace('  <div class="login-card">','''  <div class="login-visual" aria-hidden="true">
    <span class="visual-kicker"><i></i> THE ROBOT WORKSPACE</span>
    <h2>感知每一刻<br><em>掌握每一步。</em></h2>
    <p>灵心巧手的科技蓝，连接属于你的移动机器人。</p>
    <div class="robot-illustration">
      <svg viewBox="0 0 620 360" fill="none">
        <g class="illustration-grid"><path d="M30 230 310 68l280 162-280 162zM80 258 360 96M130 287 410 125M180 316 460 154M230 345 510 183M30 230 310 392M80 201 360 363M130 172 410 334M180 143 460 305M230 114 510 276"/></g>
        <ellipse class="illustration-shadow" cx="318" cy="272" rx="175" ry="49"/>
        <g class="illustration-wheel"><path d="M151 191v51c0 15 22 29 40 29 12 0 21-8 21-20v-49M424 175v51c0 15 22 29 40 29 12 0 21-8 21-20v-49"/><ellipse cx="181" cy="201" rx="31" ry="18"/><ellipse cx="454" cy="185" rx="31" ry="18"/><path d="m163 219 28 16m247-32 28 16"/></g>
        <path class="illustration-side" d="m169 158 151 88 155-90v49l-155 89-151-88z"/>
        <path class="illustration-top" d="m169 158 151-88 155 86-155 90z"/>
        <path class="illustration-detail" d="m198 157 122-70 123 69-123 72zM320 246v48m-122-90 97 56m50 0 101-58"/>
        <path class="illustration-accent" d="m233 157 87-50 88 49-88 51z"/>
        <path class="illustration-core" d="m276 155 44-26 44 25-44 26z"/>
        <path class="illustration-detail" d="m275 155 45 26 44-27M320 180v27"/>
        <path class="illustration-line" d="m213 136-61-35H73m344 94 66 38h63M320 109V38"/>
        <circle class="illustration-point" cx="213" cy="136" r="4"/><circle class="illustration-point" cx="417" cy="195" r="4"/><circle class="illustration-point" cx="320" cy="109" r="4"/>
        <g class="illustration-label"><text x="68" y="92">LIDAR / PERCEPTION</text><text x="452" y="252">MOTION / CONTROL</text><text x="327" y="42">ROBOT BASE</text></g>
      </svg>
    </div>
    <div class="visual-specs"><span><b>01</b>实时状态</span><span><b>02</b>运动控制</span><span><b>03</b>任务协同</span></div>
  </div>
  <div class="login-card">''',1)
s=s.replace('LOCAL CONTROL · 本地控制','WELCOME TO YOUR WORKSPACE')
s=s.replace('<h1>连接你的移动机器人</h1>','<h1>连接你的<br><span>移动机器人</span></h1>')
s=s.replace('    <p>实时观察位置与轨迹，掌握每一次移动。</p>','    <p>登录本地工作台，查看底盘状态与运动轨迹。</p>',1)
s=s.replace('    <div class="header-actions">','''    <div class="header-actions"><button id="themeToggle" class="theme-toggle" type="button" title="切换到浅色模式" aria-label="切换界面主题"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></svg><span id="themeToggleLabel">浅色模式</span></button>''',1)
s=s.replace('<span class="eyebrow">ROBOT WORKSPACE</span>','<span class="eyebrow">MOBILE ROBOT / WORKSPACE</span>',1)
icons={
'drive':'<path d="M4 8h16v10H4zM8 4h8v4M8 18v3m8-3v3M8 12h.01M16 12h.01M9 15h6"/>',
'diagnostics':'<path d="M3 12h4l3-7 4 14 3-7h4"/>',
'network':'<path d="M3 8a15 15 0 0 1 18 0M6 12a10 10 0 0 1 12 0M9 16a5 5 0 0 1 6 0"/><circle cx="12" cy="20" r="1"/>',
'api':'<path d="m7 6-5 6 5 6m10-12 5 6-5 6M14 3l-4 18"/>'}
labels={'drive':('驾驶与任务','DRIVE WORKSPACE'),'diagnostics':('设备诊断','SYSTEM HEALTH'),'network':('网络设置','CONNECTIVITY'),'api':('API 接入','DEVELOPER API')}
start=s.index('    <nav class="workspace-nav"');end=s.index('    <div class="connection-strip"',start)
nav=['    <nav class="workspace-nav" aria-label="控制台功能分区" role="tablist"><div class="nav-caption">WORKSPACE <span>工作空间</span></div>']
for name,(label,sub) in labels.items():
 selected=name=='drive';panel='driveView' if selected else ('diagnosticsPanel' if name=='diagnostics' else name+'Panel')
 nav.append(f'      <button class="workspace-tab'+(' selected' if selected else '')+f'" data-workspace-target="{name}" role="tab" aria-selected="{str(selected).lower()}" aria-controls="{panel}" title="{label}"><span class="nav-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none">{icons[name]}</svg></span><span class="nav-copy">{label}<small aria-hidden="true">{sub}</small></span></button>')
nav.append('''      <div class="nav-device"><span class="device-emblem" aria-hidden="true">H7</span><div><b>移动底盘</b><small>DIFFERENTIAL DRIVE</small></div></div>
      <div class="nav-footer"><span>当前访问入口</span><b id="sidebarAddress">norco.local:8080</b><small>LOCAL NETWORK · 本地连接</small></div>
    </nav>
''')
s=s[:start]+'\n'.join(nav)+s[end:]
s=s.replace('<h2>实时位置与轨迹 <span id="odomTag"','<h2>位姿与轨迹 <span id="odomTag"',1)
s=s.replace('<h2>任务 <span','<h2>任务 <span')
p.write_text(s)
print('New branded markup and navigation written')

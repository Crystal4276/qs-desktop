#!/usr/bin/env python3
"""Real battery logic with a simulated device and a recording notify-send; no hardware changes."""
from pathlib import Path
import os,subprocess,tempfile,json,time,signal,shutil
REPO = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='qs-battery-') as temp:
 r=Path(temp)
 for d in ('services','config','modules/bar','bin','runtime'): (r/d).mkdir(parents=True,exist_ok=True)
 s=(REPO / 'services/Battery.qml').read_text().replace('readonly property UPowerDevice device:', 'readonly property var device:').replace('UPower.devices.values','root.testDevices').replace('UPower.displayDevice','root.testDevice').replace('UPower.onBattery','root.testOnBattery').replace('    id: root','''    id: root
    property var testDevices: [testDevice]
    property bool testOnBattery: true
    property QtObject testDevice: QtObject {
        property bool isLaptopBattery: true
        property bool ready: true
        property real percentage: .8
        property int state: UPowerDeviceState.Discharging
    }''')
 (r/'services/Battery.qml').write_text(s)
 shutil.copy2(REPO / 'config/Theme.qml',r/'config/Theme.qml');shutil.copy2(REPO / 'modules/bar/BatteryModule.qml',r/'modules/bar/BatteryModule.qml');shutil.copy2(REPO / 'modules/bar/BatteryIcon.qml',r/'modules/bar/BatteryIcon.qml');(r/'assets').symlink_to(REPO / 'assets')
 for name in ('PreviewArea.qml', 'BarState.qml'): shutil.copy2(REPO/'modules/bar'/name,r/'modules/bar'/name)
 (r/'shell.qml').write_text('''import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.services
import qs.modules.bar
ShellRoot {
 BatteryModule { id: module }
 IpcHandler {
  target: "test"
  function set(percent: int, charge: bool): void { Battery.testOnBattery = !charge; Battery.testDevice.state = charge ? UPowerDeviceState.Charging : UPowerDeviceState.Discharging; Battery.testDevice.percentage = percent / 100; }
  function avail(on: bool): void { Battery.testDevices = on ? [Battery.testDevice] : []; }
  function loading(): void { Battery.testDevice.ready = false; Battery.testDevice.percentage = 0; }
  function loaded(percent: int): void { Battery.testDevice.percentage = percent / 100; Battery.testDevice.ready = true; }
  function desk(): void { Battery.testDevices = []; Battery.testOnBattery = false; }
  function flap(percent: int): void { Battery.testOnBattery = false; Battery.testDevice.state = UPowerDeviceState.Unknown; Battery.testDevice.percentage = percent / 100; }
  function unknown(percent: int): void { Battery.testOnBattery = false; Battery.testDevice.state = UPowerDeviceState.Unknown; Battery.testDevice.percentage = percent / 100; }
  function weak(percent: int): void { Battery.testOnBattery = false; Battery.testDevice.state = UPowerDeviceState.Discharging; Battery.testDevice.percentage = percent / 100; }
  function hold(percent: int): void { Battery.testOnBattery = false; Battery.testDevice.state = UPowerDeviceState.PendingCharge; Battery.testDevice.percentage = percent / 100; }
  function state(): string { return JSON.stringify({percent: Battery.percent, warning: Battery.warning, alerted: Battery.alerted, charging: Battery.charging, plugged: Battery.plugged, badge: module.children[0].badge, color: module.children[0].color.toString()}); }
 }
}''')
 p=r/'bin/notify-send';p.write_text('#!/usr/bin/python3\nimport json,sys\nwith open('+repr(str(r/'notifications'))+',"a") as f: f.write(json.dumps(sys.argv[1:])+"\\n")\n');p.chmod(0o755)
 env=dict(os.environ,QT_QPA_PLATFORM='offscreen', XDG_RUNTIME_DIR=str(r/'runtime'), XDG_STATE_HOME=str(r/'state'),XDG_CACHE_HOME=str(r/'cache'),PATH=str(r/'bin')+':'+os.environ['PATH'])
 env.pop('WAYLAND_DISPLAY', None)
 q=subprocess.Popen(['dbus-run-session','--','qs','-p',str(r)],env=env,stdout=(r/'log').open('w'),stderr=subprocess.STDOUT,start_new_session=True)
 try:
  time.sleep(1)
  pid=subprocess.check_output(['pgrep','-P',str(q.pid),'qs'],text=True).strip()
  def ipc(f,*args):return subprocess.check_output(['qs','ipc','--pid',pid,'call','test',f,*map(str,args)],env=env,text=True).strip()
  def state():return json.loads(ipc('state'))
  assert state()['color']=='#94e2d5',state()
  # Sans batterie (desktop) : ni prise ni alerte, même hors batterie pour UPower.
  ipc('desk');time.sleep(.1);assert not state()['plugged'],state()
  # Ouverture de session : batterie déclarée avant son pourcentage (0 tant que non chargé), pas de fausse alerte à 0 %.
  ipc('set',20,'false');ipc('loading');ipc('avail','true');time.sleep(.15);assert not (r/'notifications').exists()
  ipc('loaded',20);time.sleep(.15);assert len((r/'notifications').read_text().splitlines())==1
  for n in (30,29,15,14):ipc('set',n,'false');time.sleep(.15)
  assert state()['color']=='#f38ba8',state()
  notices=[json.loads(x) for x in (r/'notifications').read_text().splitlines()]
  assert len(notices)==2 and '--urgency=normal' in notices[0] and '--urgency=critical' in notices[1],notices
  # État passager sur batterie (Unknown après débranchement, OnBattery faux pour UPower) : pas d'alerte en double au retour.
  ipc('unknown',14);time.sleep(.15)
  ipc('set',14,'false');time.sleep(.15);assert len((r/'notifications').read_text().splitlines())==2
  assert not state()['badge'],state()
  ipc('set',50,'true');time.sleep(.1);st=state();assert st['alerted']==101 and not st['badge'],st
  ipc('set',15,'false');time.sleep(.15)
  assert len((r/'notifications').read_text().splitlines())==3
  ipc('hold',66);time.sleep(.1);st=state();assert not st['charging'] and st['plugged'] and st['badge'],st
  ipc('hold',25);time.sleep(.15);st=state();assert st['color']=='#94e2d5',st
  assert len((r/'notifications').read_text().splitlines())==3
  # Chargeur trop faible : sur secteur mais en décharge, alertes et rouge comme sur batterie.
  ipc('set',50,'true');time.sleep(.1)
  for n in (30,14):ipc('weak',n);time.sleep(.15)
  st=state();assert st['color']=='#f38ba8' and st['plugged'],st
  assert len((r/'notifications').read_text().splitlines())==5
  # UPower qui oscille sur ce chargeur (Unknown ↔ Discharging) : pas d'alerte répétée.
  ipc('flap',14);time.sleep(.15);ipc('weak',14);time.sleep(.15)
  assert len((r/'notifications').read_text().splitlines())==5
  # Recharge non vue (veille sur secteur) : retrouvée au-dessus de 40 %, l'alerte est réarmée.
  ipc('hold',80);time.sleep(.15);ipc('set',30,'false');time.sleep(.15)
  assert len((r/'notifications').read_text().splitlines())==6
  print('PASS real Battery logic: teal/red, 30% normal, 15% critical, no duplicates, recharge rearm, charge held by the limit is not charging nor red, weak charger alerts without repeats, late battery, unseen recharge, no battery')
 finally:
  os.killpg(q.pid,signal.SIGTERM);q.wait(timeout=5)
  print((r/'log').read_text())

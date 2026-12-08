'use strict';
const {app, BrowserWindow, dialog, ipcMain, session} = require('electron');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {trustedSender, allowedNavigation} = require('./security.cjs');

app.setName('Atlas');
const root = path.resolve(__dirname, '..');
let window, backend, origin, closing = false;
const token = crypto.randomBytes(32).toString('hex');
const nativeSecret = crypto.randomBytes(32).toString('hex');
const dataDir = process.env.ATLAS_DATA_DIR || path.join(app.getPath('userData'), 'data');
const python = process.env.ATLAS_PYTHON || path.join(root, '.venv', 'bin', 'python');
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => { if (window) { window.show(); window.focus(); } });
  app.whenReady().then(start).catch(error => { dialog.showErrorBox('Não foi possível iniciar o Atlas', error.message); app.quit(); });
}

async function start() {
  fs.mkdirSync(dataDir, {recursive:true, mode:0o700});
  const readyFile = path.join(dataDir, 'backend-ready.json');
  try { fs.unlinkSync(readyFile); } catch {}
  const logFile = fs.openSync(path.join(dataDir, 'desktop.log'), 'a', 0o600);
  backend = spawn(python, ['-m', 'atlas.desktop_server', '--ready-file', readyFile], {
    cwd:root, stdio:['ignore',logFile,logFile],
    env:{...process.env, ATLAS_DATA_DIR:dataDir, ATLAS_WEB_TOKEN:token, ATLAS_DESKTOP_SECRET:nativeSecret, PYTHONDONTWRITEBYTECODE:'1'},
  });
  fs.closeSync(logFile);
  let launchError;
  backend.on('error', error => {launchError=error;});
  backend.on('exit', code => {
    if (!closing && window) { dialog.showErrorBox('Atlas interrompido', `O serviço local encerrou (${code}). Suas conversas continuam salvas. Consulte ${path.join(dataDir,'desktop.log')}.`); app.quit(); }
  });
  for (let n=0;n<300;n++) {
    if (launchError) throw launchError;
    if (backend.exitCode !== null) throw new Error(`O backend encerrou. Consulte ${path.join(dataDir,'desktop.log')}.`);
    if (fs.existsSync(readyFile)) {
      const ready=JSON.parse(fs.readFileSync(readyFile,'utf8'));
      if (ready.pid===backend.pid) { origin=`http://127.0.0.1:${ready.port}`; break; }
    }
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  if (!origin) throw new Error('O serviço local não iniciou em 30 segundos.');
  for (let n=0;n<300;n++) {
    try { const response=await fetch(origin+'/api/status',{headers:{Authorization:`Bearer ${token}`}}); if (response.ok) break; } catch {}
    if (n===299) throw new Error('O backend não ficou pronto. Consulte desktop.log.');
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  window = new BrowserWindow({width:1280,height:860,minWidth:760,minHeight:560,title:'Atlas',backgroundColor:'#202020',
    icon:path.join(__dirname,'icon.svg'),autoHideMenuBar:true,show:process.env.ATLAS_SMOKE_TEST!=='1',
    webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,webviewTag:false},
  });
  const validate = event => {if (!trustedSender(event,origin,window.webContents)) throw new Error('Origem não autorizada.');};
  ipcMain.handle('atlas:connection', event => {validate(event); return {token};});
  ipcMain.handle('atlas:select-folder', async event => {
    validate(event);
    const selected=await dialog.showOpenDialog(window,{title:'Escolha a pasta do projeto',properties:['openDirectory']});
    if (selected.canceled) return {cancelled:true};
    const folder=fs.realpathSync(selected.filePaths[0]);
    const answer=await dialog.showMessageBox(window,{type:'question',title:'Permitir acesso à pasta?',
      message:`O Atlas poderá ler arquivos em:\n${folder}`,
      detail:'A permissão vale nesta sessão. Alterações, comandos e controle do computador exigirão confirmação separada. Comandos aprovados podem acessar recursos fora da pasta; o diretório de trabalho não é uma sandbox do sistema.',
      buttons:['Cancelar','Permitir leitura'],defaultId:0,cancelId:0,noLink:true});
    if (answer.response!==1) return {cancelled:true};
    const response=await fetch(origin+'/api/folders/select',{method:'POST',headers:{'Content-Type':'application/json',Authorization:`Bearer ${token}`,'X-Atlas-Desktop-Secret':nativeSecret},body:JSON.stringify({path:folder,confirmed:true})});
    const result=await response.json();
    if (!response.ok) throw new Error(result.detail || 'Não foi possível selecionar a pasta.');
    return result;
  });
  session.defaultSession.setPermissionRequestHandler(async (contents,permission,callback,details) => {
    if (contents!==window.webContents || !allowedNavigation(details.requestingUrl||contents.getURL(),origin) || permission!=='media') return callback(false);
    if ((details.mediaTypes||[]).some(type=>type!=='audio')) return callback(false);
    const answer=await dialog.showMessageBox(window,{type:'question',message:'Permitir o microfone para transcrever sua mensagem?',buttons:['Cancelar','Permitir'],defaultId:0,cancelId:0});
    callback(answer.response===1);
  });
  session.defaultSession.setPermissionCheckHandler((contents,permission,requestingOrigin)=>contents===window.webContents && allowedNavigation(requestingOrigin,origin) && permission==='media');
  window.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  window.webContents.on('will-navigate',(event,url)=>{if (!allowedNavigation(url,origin)) event.preventDefault();});
  window.on('close', async event => {
    if (closing) return;
    event.preventDefault();
    try {
      const state=await (await fetch(origin+'/api/status',{headers:{Authorization:`Bearer ${token}`}})).json();
      if (state.busy) {
        const answer=await dialog.showMessageBox(window,{type:'question',message:'Uma tarefa está em andamento. Interromper e fechar?',detail:'O histórico já salvo ficará disponível ao reabrir.',buttons:['Continuar trabalhando','Interromper e fechar'],defaultId:0,cancelId:0});
        if (answer.response!==1) return;
        await fetch(origin+'/api/task/cancel',{method:'POST',headers:{Authorization:`Bearer ${token}`}});
        for (let n=0;n<100;n++) {
          await new Promise(resolve=>setTimeout(resolve,100));
          const current=await (await fetch(origin+'/api/status',{headers:{Authorization:`Bearer ${token}`}})).json();
          if (!current.busy) break;
        }
      }
    } catch {}
    closing=true; window.destroy(); app.quit();
  });
  await window.loadURL(origin);
  if (process.env.ATLAS_SMOKE_TEST==='1') {
    console.log('ATLAS_DESKTOP_READY '+origin);
    closing=true; window.destroy(); app.quit();
  }
}
app.on('before-quit',()=>{
  closing=true;
  if (backend && backend.exitCode===null) {
    backend.kill('SIGTERM');
    setTimeout(()=>{if (backend.exitCode===null) backend.kill('SIGKILL');},3000).unref();
  }
});
app.on('window-all-closed',()=>app.quit());

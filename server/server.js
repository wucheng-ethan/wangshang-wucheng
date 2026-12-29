const http=require('http'),crypto=require('crypto');
const PORT=process.env.PORT||8701;
const ALLOWED=(process.env.ALLOWED_ORIGINS||'').split(',').map(s=>s.trim()).filter(Boolean);
const clients=new Map(); let seq=0;
function originOk(o){ if(!ALLOWED.length||!o) return true; return ALLOWED.some(a=>a===o|| (a.includes('*')&&new RegExp('^'+a.replace(/[.+?^${}()|[\]\\]/g,'\\$&').replace(/\*/g,'[^.]+')+'$').test(o))); }
function send(c,obj){ if(c.sock.destroyed)return; const p=Buffer.from(JSON.stringify(obj)); let h; if(p.length<126){h=Buffer.from([0x81,p.length]);}else if(p.length<65536){h=Buffer.alloc(4);h[0]=0x81;h[1]=126;h.writeUInt16BE(p.length,2);}else{h=Buffer.alloc(10);h[0]=0x81;h[1]=127;h.writeBigUInt64BE(BigInt(p.length),2);} c.sock.write(Buffer.concat([h,p])); }
function broadcast(obj,except){ for(const c of clients.values()) if(c!==except&&c.hello) send(c,obj); }
const server=http.createServer((req,res)=>{
  const o=req.headers.origin;
  if(o&&originOk(o)){res.setHeader('Access-Control-Allow-Origin',o);res.setHeader('Vary','Origin');}
  if(req.method==='OPTIONS'){res.writeHead(204);return res.end();}
  if(req.url==='/healthz'){res.writeHead(200,{'Content-Type':'application/json'});return res.end(JSON.stringify({ok:true,online:clients.size}));}
  if(req.url==='/api/online'){res.writeHead(200,{'Content-Type':'application/json'});return res.end(JSON.stringify({online:clients.size}));}
  res.writeHead(404);res.end('not found');
});
server.on('upgrade',(req,sock)=>{
  if(!req.url.startsWith('/ws'))return sock.destroy();
  if(!originOk(req.headers.origin)){sock.write('HTTP/1.1 403 Forbidden\r\n\r\n');return sock.destroy();}
  const key=req.headers['sec-websocket-key']; if(!key)return sock.destroy();
  const accept=crypto.createHash('sha1').update(key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  sock.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+'\r\n\r\n');
  const c={id:'c'+(++seq),sock,hello:false,buf:Buffer.alloc(0),last:Date.now(),chatAt:0};
  clients.set(c.id,c);
  sock.on('data',d=>{c.buf=Buffer.concat([c.buf,d]);c.last=Date.now();
    while(c.buf.length>=2){const op=c.buf[0]&0x0f;let len=c.buf[1]&0x7f;const masked=!!(c.buf[1]&0x80);let off=2;
      if(len===126){if(c.buf.length<4)return;len=c.buf.readUInt16BE(2);off=4;}else if(len===127){if(c.buf.length<10)return;len=Number(c.buf.readBigUInt64BE(2));off=10;}
      if(len>65536)return sock.destroy();
      const maskOff=off; if(masked)off+=4; if(c.buf.length<off+len)return;
      let payload=Buffer.from(c.buf.subarray(off,off+len));
      if(masked)for(let i=0;i<len;i++)payload[i]^=c.buf[maskOff+(i%4)];
      c.buf=c.buf.subarray(off+len);
      if(op===8)return sock.end(); if(op===9){sock.write(Buffer.from([0x8a,0]));continue;} if(op!==1)continue;
      let m; try{m=JSON.parse(payload.toString());}catch{continue;}
      handle(c,m);
    }});
  const bye=()=>{if(clients.delete(c.id)&&c.hello)broadcast({type:'leave',id:c.id});};
  sock.on('close',bye); sock.on('error',bye);
});
function clean(s,n){return String(s||'').replace(/[<>&"']/g,'').slice(0,n);}
function handle(c,m){
  if(m.type==='hello'&&!c.hello){
    c.hello=true;c.playerId=clean(m.playerId,64)||c.id;c.name=clean(m.name,24)||'武城居民';
    const peers=[...clients.values()].filter(x=>x!==c&&x.hello).map(x=>({id:x.id,playerId:x.playerId,name:x.name,state:x.state||null}));
    send(c,{type:'welcome',id:c.id,online:clients.size,peers});
    broadcast({type:'join',id:c.id,playerId:c.playerId,name:c.name},c); return;
  }
  if(!c.hello)return;
  if(m.type==='state'){
    const n=v=>Number.isFinite(+v)?+v:0;
    c.state={x:n(m.x),y:n(m.y),z:n(m.z),ry:n(m.ry),mode:['walk','drive','fly'].includes(m.mode)?m.mode:'walk',t:Date.now()};
    broadcast({type:'state',id:c.id,...c.state},c);
  }else if(m.type==='chat'){
    const now=Date.now(); if(now-c.chatAt<800)return; c.chatAt=now;
    const text=clean(m.text,120).trim(); if(!text)return;
    broadcast({type:'chat',id:c.id,name:c.name,text,t:now});
    send(c,{type:'chat',id:c.id,name:c.name,text,t:now});
  }else if(m.type==='ping'){send(c,{type:'pong',t:Date.now()});}
}
setInterval(()=>{const now=Date.now();for(const c of clients.values())if(now-c.last>60000)c.sock.destroy();},15000);
server.listen(PORT,'0.0.0.0',()=>console.log('wucheng ws on '+PORT));

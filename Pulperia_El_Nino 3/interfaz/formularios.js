'use strict';
// Validación visible y calendario grande, sin librerías ni conexión a Internet.
(()=>{
const names=new Set(['name','nombre','category','brand']);
const limits={name:150,nombre:150,category:100,brand:100,username:60,code:80,barcode:80,phone:80,telefono:80,lot:100,reference:100,reason:300,description:300,notes:1000,direccion:300,mensaje:300,ruc:100,password:128,old:128};
const patterns={username:'[A-Za-z0-9_.-]+',code:'[A-Za-z0-9._/\\-]+',barcode:'[0-9]+',phone:'[0-9+() .\\-]+',telefono:'[0-9+() .\\-]+'};
const hints={username:'Letras sin acentos, números, punto, guion o guion bajo.',code:'Letras sin acentos, números, punto, guion, barra o guion bajo.',barcode:'Solo números; se conservan los ceros iniciales.',phone:'Números y signos de formato telefónico.',telefono:'Números y signos de formato telefónico.'};
function validate(t){
 if(!t.matches('input,textarea')||!t.dataset.checked)return;
 let v=t.value.trim(), n=t.name||t.dataset.key||'', msg='';
 if(v){if(patterns[n]&&!new RegExp('^(?:'+patterns[n]+')$').test(v))msg=hints[n];
 else if(names.has(n)&&(!/\p{L}/u.test(v)||!/^[\p{L}\p{N}\p{M} .,'’&()/%+_:#º°×®™\-]+$/u.test(v)))msg='Escribe un nombre válido que incluya letras.';
 else if(t.type==='number'&&!/^[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)$/.test(v))msg='Usa números y decimales, sin letras ni exponentes.';
 else if(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/.test(v))msg='El texto contiene caracteres de control inválidos.';
 }
 t.setCustomValidity(msg);
}
function setup(t){if(t.dataset.checked)return;t.dataset.checked='1';let n=t.name||t.dataset.key||'';
 if(limits[n]&&['text','password','textarea'].includes(t.type))t.maxLength=limits[n];
 if(hints[n]){t.title=hints[n];if(['barcode','phone','telefono'].includes(n))t.inputMode=n==='barcode'?'numeric':'tel';}
 if(t.type==='number'){
  const signed=n==='qty'&&t.closest('form')?.querySelector('[name="reason"]')&&!t.closest('form')?.querySelector('[name="condition"]');
  if(!signed&&!t.hasAttribute('min'))t.min='0';
  if(!t.hasAttribute('step')||t.step==='any')t.step=['dias_vencimiento'].includes(n)?'1':['qty','stock','minimum','factor','min_qty'].includes(n)?'.001':'.01';
 }
 if(t.type==='date')attachDate(t);
 validate(t);
}
const months=['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'];
const pad=n=>String(n).padStart(2,'0'), iso=(y,m,d)=>String(y).padStart(4,'0')+'-'+pad(m+1)+'-'+pad(d);
const localToday=()=>{const d=new Date();return iso(d.getFullYear(),d.getMonth(),d.getDate());};
const days=(y,m)=>new Date(y>=100?y:y+400,m+1,0).getDate();
const weekday=(y,m)=>new Date(y>=100?y:y+400,m,1).getDay();
let current=null;
function close(restore=false){if(!current)return;const c=current;current=null;c.panel.remove();c.host?.classList.remove('calendar-host');c.button.setAttribute('aria-expanded','false');if(restore&&c.button.isConnected)c.button.focus();}
function place(){if(!current)return;let {panel,button}=current;if(!button.isConnected){close();return;}let r=button.getBoundingClientRect(),w=panel.offsetWidth,h=panel.offsetHeight;panel.style.left=Math.max(8,Math.min(r.left,window.innerWidth-w-8))+'px';panel.style.top=Math.max(8,Math.min(r.bottom+6,window.innerHeight-h-8))+'px';}
function attachDate(t){let wrap=document.createElement('div');wrap.className='date-field';t.before(wrap);wrap.append(t);let b=document.createElement('button');b.type='button';b.className='calendar-open';b.textContent='▦ Calendario';b.setAttribute('aria-label','Abrir calendario grande');b.setAttribute('aria-expanded','false');wrap.append(b);b.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();if(current?.button===b){close(true);return;}close();open(t,b);});}
function open(t,b){let d=(t.value||localToday()).split('-').map(Number);let y=d[0],m=d[1]-1;const panel=document.createElement('section');panel.className='calendar-pop';panel.setAttribute('role','dialog');panel.setAttribute('aria-label','Seleccionar fecha');let host=t.closest('dialog')||document.body;host.append(panel);if(typeof panel.showPopover==='function'){panel.setAttribute('popover','manual');panel.showPopover();}else host.classList.add('calendar-host');current={panel,button:b,input:t,host};b.setAttribute('aria-expanded','true');
 function choose(value){t.value=value;t.dispatchEvent(new Event('input',{bubbles:true}));t.dispatchEvent(new Event('change',{bubbles:true}));close(true);}
 function render(){panel.replaceChildren();let top=document.createElement('div');top.className='calendar-top';
  function button(text,title,handler,cls=''){let x=document.createElement('button');x.type='button';x.textContent=text;x.title=title;x.setAttribute('aria-label',title);x.className=cls;x.addEventListener('click',handler);return x;}
  function move(delta){let a=y*12+m+delta;if(a<12||a>9999*12+11)return;y=Math.floor(a/12);m=a%12;render();}
  top.append(button('‹','Mes anterior',()=>move(-1),'calendar-arrow'));
  let ms=document.createElement('select');ms.setAttribute('aria-label','Mes');months.forEach((name,i)=>ms.add(new Option(name,i,i===m,i===m)));ms.onchange=()=>{m=Number(ms.value);render();};top.append(ms);
  let yr=document.createElement('input');yr.type='number';yr.min=1;yr.max=9999;yr.value=y;yr.setAttribute('aria-label','Año');yr.onchange=()=>{let n=Number(yr.value);if(Number.isInteger(n)&&n>=1&&n<=9999)y=n;render();};yr.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();yr.blur();}};top.append(yr,button('›','Mes siguiente',()=>move(1),'calendar-arrow'));panel.append(top);
  let grid=document.createElement('div');grid.className='calendar-grid';['Lu','Ma','Mi','Ju','Vi','Sá','Do'].forEach(v=>{let x=document.createElement('span');x.textContent=v;grid.append(x);});let start=(weekday(y,m)+6)%7;for(let i=0;i<start;i++)grid.append(document.createElement('span'));
  for(let i=1;i<=days(y,m);i++){let v=iso(y,m,i),x=button(String(i),i+' de '+months[m]+' de '+y,()=>choose(v),'calendar-day');if(v===t.value){x.classList.add('selected');x.setAttribute('aria-pressed','true');}if(v===localToday())x.classList.add('today');x.disabled=Boolean((t.min&&v<t.min)||(t.max&&v>t.max));grid.append(x);}panel.append(grid);
  let foot=document.createElement('div');foot.className='calendar-foot';let today=localToday(),tb=button('Hoy','Seleccionar hoy',()=>choose(today));tb.disabled=Boolean((t.min&&today<t.min)||(t.max&&today>t.max));foot.append(tb);if(!t.required)foot.append(button('Limpiar','Quitar fecha',()=>choose('')));foot.append(button('Cerrar','Cerrar calendario',()=>close(true)));panel.append(foot);place();
 }
 render();panel.querySelector('select').focus();
}
function scan(){document.querySelectorAll('input,textarea').forEach(setup);if(current&&!current.input.isConnected)close();}
new MutationObserver(()=>scan()).observe(document.body,{childList:true,subtree:true});scan();
document.addEventListener('input',e=>{if(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement)validate(e.target);});
document.addEventListener('focusout',e=>{if(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement)validate(e.target);});
document.addEventListener('pointerdown',e=>{if(current&&!current.panel.contains(e.target)&&!current.button.contains(e.target))close();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&current){e.preventDefault();e.stopImmediatePropagation();close(true);}},true);
window.addEventListener('resize',place);document.addEventListener('scroll',place,true);
})();

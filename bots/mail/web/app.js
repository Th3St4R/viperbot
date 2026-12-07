"use strict";
const tg=window.Telegram?.WebApp, el=id=>document.getElementById(id);
const status=t=>el("status").textContent=t;
async function api(name,body={}){
 const response=await fetch("/api/"+name,{method:"POST",headers:{"Content-Type":"application/json","X-Telegram-Init-Data":tg?.initData||""},body:JSON.stringify(body)});
 const data=await response.json();if(!response.ok)throw Error(data.error||"خطای سرویس");return data;
}
function button(text,fn){const b=document.createElement("button");b.type="button";b.className="secondary";b.textContent=text;b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){status(e.message)}finally{b.disabled=false}};return b}
function entry(parent,text,actions){const row=document.createElement("div");row.className="entry";const p=document.createElement("p");p.dir="auto";p.textContent=text;row.append(p);const a=document.createElement("div");a.className="actions";a.append(...actions);row.append(a);parent.append(row)}
async function load(){
 const d=await api("state");const old=el("domain").value;el("domain").replaceChildren(...d.domains.map(x=>new Option(x,x)));if(d.domains.includes(old))el("domain").value=old;
 el("boxes").replaceChildren();el("messages").replaceChildren();el("count").textContent=d.boxes.length;
 for(const x of d.boxes)entry(el("boxes"),x.address,[button("کپی",async()=>{await navigator.clipboard.writeText(x.address);status("کپی شد")}),button("حذف",async()=>{if(confirm("حذف دائمی ایمیل و پیام‌ها؟")){await api("delete",{id:x.id,confirm:true});await load()}})]);
 for(const x of d.messages)entry(el("messages"),x.sender+" → "+x.address,[button("مشاهده",async()=>{const m=await api("read",{id:x.id});el("subject").textContent=m.subject;el("sender").textContent=m.from;el("body").textContent=m.text;el("reader").hidden=false}),button("حذف",async()=>{if(confirm("پیام حذف شود؟")){await api("delete-message",{id:x.id});el("reader").hidden=true;await load()}})]);
 if(!d.boxes.length)el("boxes").textContent="هنوز ایمیلی ندارید.";if(!d.messages.length)el("messages").textContent="پیامی ندارید.";status("متصل");
}
el("mode").onchange=()=>{el("sub").hidden=el("mode").value!=="custom";el("sub").required=!el("sub").hidden};
el("create").onsubmit=async e=>{e.preventDefault();const b=e.currentTarget.querySelector("button");b.disabled=true;try{const mode=el("mode").value;const d=await api("create",{domain:el("domain").value,local:el("local").value,sub:mode==="custom"?el("sub").value:mode});await load();status("ساخته شد: "+d.address)}catch(e){status(e.message)}finally{b.disabled=false}};
el("refresh").onclick=()=>load().catch(e=>status(e.message));
if(tg?.initData){tg.ready();tg.expand();load().catch(e=>status(e.message))}else{status("مینی‌اپ را از داخل ربات تلگرام باز کنید.");el("create").querySelector("button").disabled=true}
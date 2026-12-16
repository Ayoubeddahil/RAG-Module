let currentUser=null, activeFileId=null, activeFile=null, searchDebounce=null, pollTimer=null;
const $=id=>document.getElementById(id);
const uploadForm=$("upload-form"),fileInput=$("file-input"),dropzone=$("dropzone"),dropzoneText=$("dropzone-text");
const categoryInput=$("category-input"),uploadBtn=$("upload-btn"),uploadStatus=$("upload-status");
const searchInput=$("search-input"),categoryFilter=$("category-filter"),fileListEl=$("file-list"),fileCountEl=$("file-count");
const viewerTitle=$("viewer-title"),viewerEmpty=$("viewer-empty"),pdfViewer=$("pdf-viewer");

async function api(url,opts={}){const r=await fetch(url,opts);let d={};try{d=await r.json()}catch{};if(r.status===401){location.href="/login/user";throw new Error("auth");}return {r,d};}
async function init(){
  const {d}=await api("/api/auth/me"); if(!d.authenticated){location.href="/login/user";return;}
  currentUser=d;
  $("account-label").textContent="👤 "+d.username;
  $("role-badge").textContent=d.role==="admin"?"ADMIN":"UTILISATEUR";
  $("role-badge").classList.toggle("admin",d.role==="admin");
  $("permission-text").textContent=d.role==="admin"?"Tous les droits : consulter, téléverser, supprimer tous les documents et gérer les rôles.":"Consulter les documents, téléverser et supprimer uniquement vos propres documents.";
  if(d.role==="admin"){ $("admin-panel").hidden=false; loadUsers(); }
  loadCategories();loadFiles();resetChat();loadRagStatus();
}
dropzone.addEventListener("click",()=>fileInput.click());
fileInput.addEventListener("change",()=>{if(fileInput.files.length)dropzoneText.textContent=fileInput.files[0].name});
["dragover","dragleave","drop"].forEach(evt=>dropzone.addEventListener(evt,e=>{e.preventDefault();if(evt==="dragover")dropzone.classList.add("dragover");else dropzone.classList.remove("dragover")}));
dropzone.addEventListener("drop",e=>{if(e.dataTransfer.files.length){fileInput.files=e.dataTransfer.files;dropzoneText.textContent=e.dataTransfer.files[0].name}});
uploadForm.addEventListener("submit",async e=>{
 e.preventDefault();if(!fileInput.files.length){showStatus("Veuillez choisir un PDF ou un PPTX.","error");return}
 const fd=new FormData();fd.append("file",fileInput.files[0]);fd.append("category",categoryInput.value.trim());uploadBtn.disabled=true;
 try{const {r,d}=await api("/api/upload",{method:"POST",body:fd});showStatus(r.ok?"Fichier téléversé, indexation en cours…":(d.error||"Erreur"),r.ok?"success":"error");if(r.ok){uploadForm.reset();dropzoneText.textContent="Cliquer ou glisser un fichier PDF ou PPTX ici";await loadCategories();await loadFiles()}}finally{uploadBtn.disabled=false}
});
function showStatus(m,t){uploadStatus.textContent=m;uploadStatus.className="status "+t}
async function loadFiles(){
 const p=new URLSearchParams();if(searchInput.value.trim())p.set("q",searchInput.value.trim());if(categoryFilter.value)p.set("category",categoryFilter.value);
 const {d}=await api("/api/files?"+p);renderFileList(d);
}
async function loadCategories(){
 const {d}=await api("/api/categories");const cur=categoryFilter.value;categoryFilter.innerHTML='<option value="">Toutes les catégories</option>';
 d.forEach(c=>{const o=document.createElement("option");o.value=c;o.textContent=c;categoryFilter.appendChild(o)});categoryFilter.value=cur;
}
const STATUS_LABELS={indexed:"✓ indexé",pending:"⏳ en attente",indexing:"⏳ indexation…",error:"⚠ erreur"};
function renderFileList(files){
 fileCountEl.textContent=files.length;fileListEl.innerHTML="";
 // Relance automatique tant qu'un document est en cours d'indexation.
 clearTimeout(pollTimer);
 if(files.some(f=>f.index_status==="pending"||f.index_status==="indexing"))pollTimer=setTimeout(loadFiles,3000);
 if(activeFile){const fresh=files.find(f=>f.id===activeFile.id);if(fresh)activeFile=fresh;updateChatScope();}
 if(!files.length){fileListEl.innerHTML='<p style="color:#64748b;font-size:14px;">Aucun document trouvé.</p>';return}
 files.forEach(f=>{
  const item=document.createElement("div");item.className="file-item"+(f.id===activeFileId?" active":"");
  const st=f.index_status||"pending";
  const badgeTitle=st==="error"?(f.index_error||"Erreur d'indexation"):(st==="indexed"?`${f.chunk_count} passage(s) indexé(s)`:"Le document sera interrogeable par l'assistant une fois indexé");
  item.innerHTML=`<div class="file-info">${f.category?`<span class="tag">${escapeHtml(f.category)}</span>`:""}<span class="file-name" title="${escapeHtml(f.name)}">${f.file_type==="pptx"?'<span class="type-badge">PPTX</span>':""}${escapeHtml(f.name)}</span><span class="file-meta">${f.size} · ${formatDate(f.uploaded_at)} · par ${escapeHtml(f.owner_username)}<span class="index-badge ${st}" title="${escapeHtml(badgeTitle)}">${STATUS_LABELS[st]||st}</span></span></div><div class="file-actions">${f.can_delete&&(st==="error"||st==="indexed")?`<button class="reindex-btn" title="Réindexer">↻</button>`:""}${f.can_delete?`<button class="delete-btn" title="Supprimer">🗑</button>`:""}</div>`;
  item.addEventListener("click",e=>{if(e.target.closest(".file-actions"))return;viewFile(f)});
  const del=item.querySelector(".delete-btn");if(del)del.addEventListener("click",()=>deleteFile(f.id));
  const rei=item.querySelector(".reindex-btn");if(rei)rei.addEventListener("click",()=>reindexFile(f.id));
  fileListEl.appendChild(item);
 });
}
async function reindexFile(id){
 const {r,d}=await api(`/api/files/${id}/reindex`,{method:"POST"});
 if(!r.ok)alert(d.error||"Impossible de relancer l'indexation.");await loadFiles();
}
function escapeHtml(s){const d=document.createElement("div");d.textContent=s;return d.innerHTML}
function formatDate(s){return new Date(s).toLocaleDateString("fr-FR",{day:"2-digit",month:"2-digit",year:"numeric"})}
function viewFile(f,page){
 activeFileId=f.id;activeFile=f;viewerTitle.textContent=f.name;
 if(f.file_type==="pptx"){
  pdfViewer.hidden=true;pdfViewer.src="";viewerEmpty.hidden=false;
  viewerEmpty.innerHTML=`Les présentations PPTX ne s'affichent pas dans le navigateur.<br><a href="/api/files/${f.id}/view">⬇ Télécharger ${escapeHtml(f.name)}</a>${page?`<br>Diapositive citée : ${page}`:""}`;
 }else{
  viewerEmpty.hidden=true;pdfViewer.hidden=false;
  // On vide d'abord la source : changer seulement le #page ne recharge pas toujours la visionneuse.
  pdfViewer.src="about:blank";const url=`/api/files/${f.id}/view${page?`#page=${page}`:""}`;setTimeout(()=>{pdfViewer.src=url},30);
 }
 updateChatScope();loadFiles();
}
async function deleteFile(id){
 if(!confirm("Supprimer ce document ?"))return;
 const {r,d}=await api(`/api/files/${id}`,{method:"DELETE"});if(r.ok){if(activeFileId===id){activeFileId=null;activeFile=null;pdfViewer.hidden=true;pdfViewer.src="";viewerEmpty.hidden=false;viewerEmpty.textContent="Sélectionnez un document pour l'afficher ici.";viewerTitle.textContent="Aperçu";updateChatScope()}await loadCategories();await loadFiles()}else alert(d.error||"Erreur lors de la suppression.");
}
searchInput.addEventListener("input",()=>{clearTimeout(searchDebounce);searchDebounce=setTimeout(loadFiles,250)});
categoryFilter.addEventListener("change",loadFiles);
$("logout-btn").addEventListener("click",async()=>{await fetch("/api/auth/logout",{method:"POST"});location.href="/login/user"});

async function loadUsers(){
 const {d}=await api("/api/admin/users");const box=$("users-list");box.innerHTML="";
 if(!d.length){box.innerHTML='<p style="color:#64748b;font-size:14px;">Aucun utilisateur.</p>';return}
 d.forEach(u=>{
  const row=document.createElement("div");row.className="user-row";
  row.innerHTML=`<div class="user-main"><strong>${escapeHtml(u.username)}</strong><span class="user-meta">${u.document_count} document(s) · créé le ${formatDate(u.created_at)}</span></div><div class="user-actions"><span class="user-role ${u.role==='admin'?'admin':''}">${u.role==='admin'?'ADMIN':'UTILISATEUR'}</span><select data-id="${u.id}" aria-label="Rôle de ${escapeHtml(u.username)}"><option value="user">Utilisateur</option><option value="admin">Administrateur</option></select><button class="session-btn" data-id="${u.id}" title="Terminer toutes les sessions de cet utilisateur">🔒 Terminer session</button><button class="delete-user-btn" data-id="${u.id}" title="Supprimer cet utilisateur et ses documents">🗑 Supprimer</button></div>`;
  const select=row.querySelector("select");select.value=u.role;
  select.addEventListener("change",async()=>{
    const newRole=select.value;
    const {r,d}=await api(`/api/admin/users/${u.id}/role`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({role:newRole})});
    if(!r.ok){alert(d.error||"Impossible de modifier le rôle.");select.value=u.role}else{u.role=newRole;await loadUsers()}
  });

  row.querySelector(".session-btn").addEventListener("click",async()=>{
    if(!confirm(`Terminer toutes les sessions de ${u.username} ?`))return;
    const {r,d}=await api(`/api/admin/users/${u.id}/session`,{method:"DELETE"});
    if(r.ok){alert(d.message||"Session terminée.");}else alert(d.error||"Impossible de terminer la session.");
  });

  row.querySelector(".delete-user-btn").addEventListener("click",async()=>{
    const extra=u.document_count>0?` Cela supprimera également ses ${u.document_count} document(s).`:"";
    if(!confirm(`Supprimer définitivement l'utilisateur ${u.username} ?${extra}`))return;
    const {r,d}=await api(`/api/admin/users/${u.id}`,{method:"DELETE"});
    if(r.ok){await loadUsers();await loadCategories();await loadFiles();}else alert(d.error||"Impossible de supprimer l'utilisateur.");
  });

  box.appendChild(row);
 });
}
// ==============================
// CHAT ASSISTANT (RAG)
// ==============================
const chatToggle=$("chat-toggle"),chatBox=$("chatbox"),chatClose=$("chat-close"),chatForm=$("chat-form");
const chatInput=$("chat-input"),chatMessages=$("chat-messages"),chatSend=$("chat-send");
const chatScope=$("chat-scope-doc"),chatScopeName=$("chat-scope-name"),chatStatus=$("chat-status");
const MAX_HISTORY=12;            // messages (6 échanges) envoyés pour les questions de suivi
let chatHistory=[];

async function loadRagStatus(){
  try{
    const {d}=await api("/api/rag/status");const llm=d.llm||{};
    if(llm.available&&llm.model_ready){chatStatus.textContent=`Modèle : ${llm.model}`;chatStatus.className="ok";}
    else if(llm.available){chatStatus.textContent=`Modèle « ${llm.model} » non téléchargé (ollama pull ${llm.model})`;chatStatus.className="ko";}
    else{chatStatus.textContent="Ollama indisponible : réponses dégradées";chatStatus.className="ko";}
  }catch{chatStatus.textContent="";}
}

function updateChatScope(){
  const ok=activeFile&&activeFile.index_status==="indexed";
  chatScope.disabled=!ok;if(!ok)chatScope.checked=false;
  chatScopeName.textContent=activeFile?`(${activeFile.name})`:"";
}

// Texte du modèle -> HTML sûr : échappement, **gras**, listes simples, citations [n] cliquables.
function formatAnswer(text){
  let html=escapeHtml(text);
  html=html.replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>");
  html=html.replace(/^\s*[-•*]\s+/gm,"• ");
  html=html.replace(/\[(\d{1,2})\]/g,'<span class="cite" data-ref="$1" title="Voir la source $1">$1</span>');
  return html.replace(/\n/g,"<br>");
}

function addChatMessage(text,sender,extra={}){
  const wrapper=document.createElement("div");
  wrapper.className="chat-message "+sender+(extra.notFound?" notfound":"");
  if(sender==="bot"){const a=document.createElement("div");a.className="chat-avatar";a.textContent="🤖";wrapper.appendChild(a);}
  const bubble=document.createElement("div");bubble.className="chat-bubble";
  bubble.innerHTML=sender==="bot"?formatAnswer(text):escapeHtml(text).replace(/\n/g,"<br>");
  if(extra.sources&&extra.sources.length)bubble.appendChild(renderSources(extra.sources));
  if(extra.warning){const w=document.createElement("div");w.className="chat-warning";w.textContent="⚠️ "+extra.warning;bubble.appendChild(w);}
  bubble.querySelectorAll(".cite").forEach(c=>c.addEventListener("click",()=>{
    const it=bubble.querySelector(`.source-item[data-ref="${c.dataset.ref}"]`);
    if(it){it.open=true;it.classList.remove("flash");void it.offsetWidth;it.classList.add("flash");it.scrollIntoView({block:"nearest",behavior:"smooth"});}
  }));
  wrapper.appendChild(bubble);chatMessages.appendChild(wrapper);chatMessages.scrollTop=chatMessages.scrollHeight;
}

function renderSources(sources){
  const box=document.createElement("div");box.className="chat-sources";
  box.innerHTML='<div class="chat-sources-title">Sources</div>';
  sources.forEach(src=>{
    const it=document.createElement("details");it.className="source-item";it.dataset.ref=src.ref;
    it.innerHTML=`<summary><span class="source-ref">[${src.ref}]</span><span class="source-doc" title="${escapeHtml(src.document)}">${escapeHtml(src.document)}</span><span class="source-page">p. ${src.page}</span><button type="button" class="source-open">Ouvrir</button></summary><div class="source-excerpt">« ${escapeHtml(src.extrait)} »</div>`;
    it.querySelector(".source-open").addEventListener("click",e=>{e.preventDefault();openSource(src)});
    box.appendChild(it);
  });
  return box;
}

async function openSource(src){
  let f=activeFile&&activeFile.id===src.doc_id?activeFile:null;
  if(!f){const {d}=await api("/api/files");f=(d||[]).find(x=>x.id===src.doc_id);}
  if(!f){alert("Ce document n'existe plus.");return;}
  viewFile(f,src.page);
  if(window.innerWidth<900)chatBox.classList.add("hidden");
}

function addTypingIndicator(){
  const t=document.createElement("div");t.id="chat-typing";t.className="chat-message bot";
  t.innerHTML='<div class="chat-avatar">🤖</div><div class="chat-bubble typing"><span></span><span></span><span></span></div>';
  chatMessages.appendChild(t);chatMessages.scrollTop=chatMessages.scrollHeight;
}
function removeTypingIndicator(){const t=$("chat-typing");if(t)t.remove();}

function resetChat(){
  chatHistory=[];chatMessages.innerHTML="";
  addChatMessage(`Bonjour ${currentUser?currentUser.username:""} 👋 ! Posez-moi une question sur les documents : je réponds uniquement à partir de leur contenu et j'indique les pages sources. Vous pouvez enchaîner avec des questions complémentaires.`,"bot");
}

async function sendChatMessage(message){
  message=message.trim();if(!message)return;
  addChatMessage(message,"user");
  chatInput.value="";chatInput.disabled=true;chatSend.disabled=true;addTypingIndicator();
  const body={message,history:chatHistory.slice(-MAX_HISTORY)};
  if(chatScope.checked&&activeFile)body.doc_id=activeFile.id;
  try{
    const {r,d}=await api("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    removeTypingIndicator();
    if(r.ok){
      addChatMessage(d.reply,"bot",{sources:d.sources,warning:d.warning,notFound:d.found===false});
      chatHistory.push({role:"user",content:message},{role:"assistant",content:d.reply});
    }else addChatMessage(d.error||"Une erreur est survenue.","bot");
  }catch(error){
    removeTypingIndicator();if(error.message!=="auth")addChatMessage("Impossible de contacter l'assistant.","bot");
  }finally{chatInput.disabled=false;chatSend.disabled=false;chatInput.focus();}
}

chatToggle.addEventListener("click",()=>{chatBox.classList.toggle("hidden");if(!chatBox.classList.contains("hidden")){chatInput.focus();loadRagStatus();}});
chatClose.addEventListener("click",()=>chatBox.classList.add("hidden"));
$("chat-expand").addEventListener("click",()=>chatBox.classList.toggle("expanded"));
$("chat-new").addEventListener("click",resetChat);
chatForm.addEventListener("submit",e=>{e.preventDefault();sendChatMessage(chatInput.value);});
document.querySelectorAll(".chat-suggestions button").forEach(b=>b.addEventListener("click",()=>sendChatMessage(b.dataset.message)));

init();

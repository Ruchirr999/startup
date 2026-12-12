(() => {
  const dialog=document.createElement('dialog');
  document.body.append(dialog);
  dialog.id='importDialog';
  dialog.innerHTML=`<style>
    #importDialog{width:min(880px,95vw);max-height:90vh;margin:auto;border:0;border-radius:16px;padding:22px;color:var(--text);background:var(--surface);box-shadow:var(--modal-shadow)}
    #importDialog :is(button,input,textarea,select){font:inherit;border:1px solid var(--border);border-radius:8px;padding:7px;margin:3px;max-width:96%}
    #importDialog button{cursor:pointer;background:var(--surface);color:var(--text)}
    #importDialog button:hover{background:var(--hover)}
    #importDialog button.primary{background:var(--accent);color:var(--on-accent)}
    #importDialog textarea{width:98%}
    #importDialog section{border:1px solid var(--border);border-radius:10px;margin:10px 0;padding:10px}
    #importDialog details{padding:7px;overflow-wrap:anywhere;white-space:pre-wrap}
    #importDialog summary{cursor:grab}
    #importDialog small{display:block;color:var(--muted);margin:6px}
    #impStatus{position:sticky;top:0;background:var(--surface);color:var(--warn);padding:6px;z-index:1}
  </style>
  <button style="float:right" id="impClose" aria-label="Close import">Close ×</button><h2 style="font-size:21px;letter-spacing:-.02em">Import sources</h2>
  <div id="impStatus" role="status"></div>
  <div id="impBody">
  <div id="impSetup">
    <textarea id="impUrls" rows="3" placeholder="One YouTube, playlist or public HTTPS article link per line. Optional video length in seconds after a space."></textarea>
    <input type="file" multiple id="impFiles" accept=".md,.txt,.pdf,.docx,.pptx,.jpg,.jpeg,.webp,.png,.mp3,.wav,.mp4,.webm,.mov">
    <small>12 MB total · Documents, slides, images, audio or video. Office files use text only.</small>
    <textarea rows="4" placeholder="Or paste notes. Separate topics with blank lines." id="impText"></textarea>
    <small>Media and PDFs go to Gemini for extraction. AI grouping and generation send extracted content to Gemini and may incur charges. Drafts are stored locally. Check AI-reported pages and times.</small>
    <select id="impMode"><option value="quick">One chapter per source</option><option value="smart">AI topic grouping</option></select>
    <button class="primary" id="impStart">Prepare outline</button>
    <section id="impDrafts"></section>
  </div>
  <div id="impEditor" hidden>
    <button id="impBack">‹ Sources and drafts</button>
    <input placeholder="Notebook" id="impBook" maxlength="150" list="books">
    <input id="impLanguage" value="English" size="10" aria-label="Output language">
    <small>Use an existing chapter name to add a separate board there. Drag chapters or topics to reorder. Open a topic to read it.</small>
    <div id="impControls"></div>
    <textarea rows="2" id="impPrompt" placeholder="Describe how to organise your chapters"></textarea>
    <button id="impAI">Preview AI grouping</button>
    <button id="impMatch">Suggest placement in existing chapters</button>
    <section hidden id="impPreview"></section>
    <div id="impRows"></div>
    <button id="impSave">Save draft</button>
    <button id="impReference">Use as notebook reference</button>
    <button id="impGenerate" class="primary">Approve and generate</button>
  </div></div>`;
  const el=id=>document.getElementById('imp'+id);
  const msg=text=>{el('Status').textContent=text};
  let doc,outline,units,undo=[],redo=[],drag,busy=false;
  function node(parent,tag,text){
    const x=document.createElement(tag);
    if(text!=null)x.textContent=text;
    parent.append(x);
    return x;
  }
  function button(parent,text,handler,disabled=false){
    const b=node(parent,'button',text);
    b.onclick=handler;b.disabled=disabled;
    return b;
  }
  async function request(payload){
    let r,d;
    try{
      r=await fetch('/api/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      d=await r.json();
    }catch{
      throw Error('Connection interrupted. Check the server and reopen drafts before retrying.');
    }
    if(!r.ok)throw Error(d.error||'Could not process this request. Please retry.');
    return d;
  }
  async function run(fn){
    if(busy)return;
    busy=true;el('Body').inert=true;msg('Preparing…');
    try{await fn()}catch(e){msg(e.message)}
    finally{busy=false;el('Body').inert=false}
  }
  async function job(payload){
    const {job}=await request(payload);
    return poll(job);
  }
  async function poll(job){
    let delay=500;
    for(;;){
      await new Promise(resolve=>setTimeout(resolve,delay));
      delay=Math.min(4500,delay*1.3);
      const d=await request({action:'poll',job});
      if(d.status==='done'){msg('');return d.result}
      if(d.status==='failed')throw Error(d.message);
      msg(d.message);
    }
  }
  function payload(action){
    return {action,draft:doc.draft,version:doc.version,outline,book:el('Book').value.trim(),language:el('Language').value};
  }
  function openDraft(d){
    doc=d;outline=structuredClone(d.outline);undo=[];redo=[];
    units=new Map(d.units.map(u=>[u.id,u]));
    el('Setup').hidden=true;el('Editor').hidden=false;
    el('Prompt').value='';
    el('Book').value=d.reference||state.currentData?.source?.notebook_id||'Inbox';
    msg(d.warning||'');render();dialog.scrollTop=0;
  }
  function setup(){
    run(async()=>{
      el('Setup').hidden=false;el('Editor').hidden=true;
      const list=el('Drafts');list.replaceChildren();
      node(list,'strong','Saved drafts');
      const {drafts,active}=await request({action:'list'});
      if(active)button(list,'Follow active job',()=>run(async()=>{
        const result=await poll(active);
        if(result.ids){await loadRuns(result.ids[0]);dialog.close()}
        else if(result.draft)openDraft(result);
        else msg('Job finished. Reopen your saved draft.');
      }));
      for(const d of drafts)button(list,d.title+' · '+new Date(d.time*1000).toLocaleString(),
        ()=>run(async()=>openDraft(await job({action:'load',draft:d.id}))));
      msg('');
    });
  }
  document.getElementById('importsOpen').onclick=()=>{dialog.showModal();if(!doc)setup()};
  el('Close').onclick=()=>dialog.close();
  el('Back').onclick=()=>{
    if(JSON.stringify(doc.outline)!==JSON.stringify(outline)&&!confirm('Discard unsaved changes?'))return;
    doc=null;setup();
  };
  el('Start').onclick=()=>run(async()=>{
    const items=[];
    for(const line of el('Urls').value.split('\n').map(x=>x.trim()).filter(Boolean)){
      const [url,length,extra]=line.split(/\s+/);
      let u;
      try{u=new URL(url)}catch{throw Error('Check the link on line '+(items.length+1))}
      const yt=/^(www\.|m\.)?(youtube\.com|youtu\.be)$/.test(u.hostname);
      const kind=yt?(u.pathname==='/playlist'?'playlist':'youtube'):'web';
      if(extra||length&&(kind!=='youtube'||!/^\d+$/.test(length)||+length<1))throw Error('Enter one URL per line and optional video duration in seconds.');
      items.push({kind,url,duration:length?+length:null});
    }
    const text=el('Text').value.trim();
    let bytes=new Blob([text]).size;
    for(const f of el('Files').files){
      bytes+=f.size;
      if(bytes>12000000)throw Error('Choose smaller files. The upload limit is 12 MB total.');
      const data=await new Promise((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve(reader.result.split(',')[1]);
        reader.onerror=()=>reject(Error('Could not read '+f.name));
        reader.readAsDataURL(f);
      });
      items.push({kind:'file',name:f.name,data});
    }
    if(text)items.push({kind:'text',text});
    if(!items.length)throw Error('Add a link, file or pasted notes first.');
    const body={action:'import',items,mode:el('Mode').value};
    if(new Blob([JSON.stringify(body)]).size>18000000)throw Error('Split the upload into smaller batches.');
    openDraft(await job(body));
  });
  function change(fn){
    undo.push(structuredClone(outline));if(undo.length>50)undo.shift();
    redo=[];fn();render();
  }
  function move(id,target,before){
    const from=outline.chapters.find(c=>c.units.includes(id));
    if(from?.locked||target?.locked||id===before)return;
    if(!target&&from&&from.units.length===1&&outline.chapters.length===1){
      msg('Keep at least one topic in the outline.');return;
    }
    change(()=>{
      const src=from?.units||outline.excluded;
      src.splice(src.indexOf(id),1);
      const dest=target?.units||outline.excluded;
      dest.splice(before?dest.indexOf(before):dest.length,0,id);
      if(from&&!src.length)outline.chapters.splice(outline.chapters.indexOf(from),1);
    });
  }
  function draggable(x,item,drop){
    x.draggable=true;
    x.ondragstart=e=>{drag=item;e.dataTransfer.setData('text/plain','move');e.stopPropagation()};
    x.ondragover=e=>e.preventDefault();
    x.ondrop=e=>{e.preventDefault();e.stopPropagation();if(drag)drop(drag);drag=null};
    x.ondragend=()=>{drag=null};
  }
  function render(){
    el('Preview').hidden=true;
    const rows=el('Rows'),bar=el('Controls'),cs=outline.chapters;
    rows.replaceChildren();bar.replaceChildren();
    el('Reference').textContent=doc.anchor?'Remove notebook reference':'Use as notebook reference';
    for(const [label,src,dst] of [['Undo',undo,redo],['Redo',redo,undo]]){
      button(bar,label,()=>{dst.push(outline);outline=src.pop();render()},!src.length);
    }
    button(bar,'Reset',()=>change(()=>outline=structuredClone(doc.initial)));
    button(bar,'＋ Chapter',()=>change(()=>cs.push({title:'Chapter '+(cs.length+1),units:[],locked:false})),cs.length>=60);
    const slider=node(bar,'input');slider.type='range';slider.id='impCount';slider.min=1;
    slider.max=Math.min(units.size-outline.excluded.length,60)||1;slider.value=cs.length;
    const count=node(bar,'span',cs.length+' chapters');
    slider.oninput=()=>{slider.dataset.changed='1';count.textContent=slider.value+' chapters'};
    button(bar,'Preview count',()=>propose('count'));
    const assigned=cs.flatMap(c=>c.units);
    node(bar,'small',assigned.length+' of '+units.size+' topics included · '+outline.excluded.length+' excluded');
    const seen=new Map();
    for(const id of assigned){
      const u=units.get(id),pos=doc.units.indexOf(u);
      if(seen.get(u.source)>pos){node(bar,'small','Source order changed. Check prerequisites before generating.');break}
      seen.set(u.source,pos);
    }
    for(const [i,c] of [...cs,null].entries()){
      const box=node(rows,'section');
      if(c){
        const title=node(box,'input');title.value=c.title;title.maxLength=180;title.size=35;title.disabled=c.locked;
        title.setAttribute('aria-label','Chapter '+(i+1));
        title.oninput=()=>{
          if(!title.dataset.edited){undo.push(structuredClone(outline));title.dataset.edited='1'}
          redo=[];c.title=title.value;el('Preview').hidden=true;
          bar.querySelector('button').disabled=false;bar.querySelectorAll('button')[1].disabled=true;
        };
        title.onblur=()=>delete title.dataset.edited;
        button(box,c.locked?'Unlock':'Lock',()=>change(()=>c.locked=!c.locked),!c.units.length);
        const reorder=j=>{if(j!==i&&!c.locked&&!cs[j].locked)change(()=>cs.splice(j,0,cs.splice(i,1)[0]))};
        const handle=node(box,'span',' ⠿ ');
        if(!c.locked)draggable(handle,{chapter:i},d=>{if(d.chapter!=null)reorderFrom(d.chapter)});
        function reorderFrom(j){if(!cs[j].locked)change(()=>cs.splice(i,0,cs.splice(j,1)[0]))}
        for(const j of [i-1,i+1])button(box,j<i?'↑':'↓',()=>reorder(j),c.locked||!cs[j]||cs[j].locked);
        button(box,'Merge ↓',()=>change(()=>c.units.push(...cs.splice(i+1,1)[0].units)),c.locked||!cs[i+1]||cs[i+1].locked);
        button(box,'Exclude chapter',()=>change(()=>outline.excluded.push(...cs.splice(i,1)[0].units)),c.locked||cs.length===1);
        box.ondragover=e=>e.preventDefault();
        box.ondrop=e=>{e.preventDefault();if(drag?.id)move(drag.id,c);else if(drag&&!c.locked)reorderFrom(drag.chapter);drag=null};
      }else node(box,'strong','Excluded');
      const ids=c?.units||outline.excluded;
      ids.forEach((id,j)=>{
        const u=units.get(id),detail=node(box,'details');
        const summary=node(detail,'summary',u.label+' · '+u.location+' — '+u.text.slice(0,85));
        if(!c?.locked)draggable(summary,{id},d=>{if(d.id)move(d.id,c,id)});
        if(!c||c.locked)node(detail,'p',u.text);
        if(c?.locked)return;
        if(c){
          const text=node(detail,'textarea');text.readOnly=true;text.rows=5;text.value=u.text;
          text.setAttribute('aria-label','Place the cursor where this topic should split');
          button(detail,'Split text at cursor',()=>run(async()=>{
            check();
            const offset=Array.from(text.value.slice(0,text.selectionStart)).length;
            if(!offset||offset===Array.from(text.value).length)throw Error('Place the cursor between two passages.');
            if(!confirm('Save this split and current changes? This starts a new undo history.')){msg('');return}
            const book=el('Book').value;
            openDraft(await job({...payload('split'),unit:id,offset}));
            el('Book').value=book;
          }));
        }
        const select=node(detail,'select');
        node(select,'option','Move to…');
        [...cs,null].forEach((dest,k)=>{
          if(dest!==c&&!dest?.locked)node(select,'option',dest?.title||'Excluded').value=k;
        });
        select.onchange=()=>{if(select.selectedIndex)move(id,cs[+select.value])};
        button(detail,'↑',()=>move(id,c,ids[j-1]),!j);
        button(detail,'↓',()=>move(id,c,ids[j+2]),j===ids.length-1);
        if(c&&j)button(detail,'Split here',()=>change(()=>cs.splice(i+1,0,{title:c.title.slice(0,160)+' · '+(cs.length+1),units:ids.splice(j),locked:false})),cs.length>=60);
      });
    }
  }
  function check(){
    if(!outline.chapters.length||outline.chapters.some(c=>!c.units.length||!c.title.trim()))throw Error('Every chapter needs a name and at least one topic.');
    if(!el('Book').value.trim())throw Error('Choose a notebook first.');
  }
  function propose(action,match=false){
    run(async()=>{
      check();
      const names=Object.keys(state.notebooks[el('Book').value.trim()]||{});
      if(match&&!names.length)throw Error('Select a notebook with existing chapters.');
      const prompt=(match?'Use these exact chapter names for matching topics and create new chapters for unrelated topics. '+JSON.stringify(names)+' ':'')+el('Prompt').value;
      const {proposal}=await job({...payload(action),prompt,count:match||action==='suggest'&&!el('Count').dataset.changed?null:+el('Count').value});
      const box=el('Preview');box.replaceChildren();box.hidden=false;
      for(const c of proposal.chapters){
        const line=node(box,'details');
        node(line,'summary',c.title+' · '+c.units.length+' topics');
        for(const id of c.units)node(line,'small',units.get(id).location+' · '+units.get(id).text.slice(0,150));
      }
      button(box,'Apply proposal',()=>change(()=>outline=proposal));
      button(box,'Discard',()=>box.hidden=true);
      box.scrollIntoView({block:'nearest'});
    });
  }
  el('AI').onclick=()=>propose('suggest');
  el('Match').onclick=()=>propose('suggest',true);
  async function save(action='save'){
    check();doc=await job(payload(action));render();msg('Draft saved.');
  }
  el('Save').onclick=()=>run(()=>save());
  el('Reference').onclick=()=>run(()=>save(doc.anchor?'detach':'reference'));
  el('Generate').onclick=()=>run(async()=>{
    check();
    if(!confirm('Generate '+outline.chapters.length+' boards in '+el('Book').value+'? '+outline.excluded.length+' topics excluded. Gemini usage may incur charges.')){msg('');return}
    await save();
    const result=await job({...payload('generate'),approved:true});
    await loadRuns(result.ids[0]);dialog.close();
  });
})();

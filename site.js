'use strict';
// Only loaded by the local site. Session credentials belong to the browser.
window.site=(()=>{
  Object.assign(icons,{
    gear:'M10 2h4l.6 2.5 1.8.9 2.5-.9 2 3.5-1.9 1.8v4.4l1.9 1.8-2 3.5-2.5-.9-1.8.9L14 22h-4l-.6-2.5-1.8-.9-2.5.9-2-3.5L5 14.2V9.8L3.1 8l2-3.5 2.5.9 1.8-.9z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0',
    lock:'M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3 M12 15v2',
    plug:'M10 6V2m5 4V2M6 6h13v3a6.5 6.5 0 0 1-13 0z M12.5 16v2a3 3 0 0 1-3 3H5',
    copy:'M8 8h12v13H8z M4 16H3V3h12v1',house:'M3 11l9-8 9 8v10h-7v-7h-4v7H3z',
    model:'M12 2 2 7l10 5 10-5z M2 12l10 5 10-5 M2 17l10 5 10-5',exit:'M10 4H4v16h6 M9 12h12l-5-5m5 5-5 5'
  });
  const html=document.documentElement;
  const ui=$('siteTemplate').content.cloneNode(true);decorate(ui);$('stage').before(ui);
  const homeTab=button('工作台',()=>home(),'','house');homeTab.id='homeTab';
  document.querySelector('nav').prepend(homeTab,$('libraryTab'));
  $('stage').hidden=true;
  $('home').setAttribute('aria-label','工作台主页');$('home').querySelector('span').textContent='暗房';
  $('graphTab').replaceChildren(icon('flow'),'Graph');
  $('account').replaceChildren(icon('gear'),el('span','设置'));$('account').setAttribute('aria-label','设置');
  $('spaceHint').hidden=$('mcpPanel').hidden=true;
  let pilot=false;
  const edge=location.protocol==='https:';
  wire('account',()=>settings(pilot?'session':'model'));wire('home',()=>home());
  wire('deskAlbums',collections);wire('deskUpload',batchImages);wire('deskImport',importDialog);
  wire('sampleCard',()=>openCollection(guest));

  function setPoints(available,held=app.state?.wallet?.held){
    if(!pilot||!$('walletTab'))return;
    const value=Number.isFinite(available)?String(available):'—';
    const tab=$('walletTab'),label=`可用 ${value} 点`+(held>0?` · 占用 ${held} 点`:'');
    tab.replaceChildren(el('b',value+' 点'),el('span','用量'));
    if(held>0)tab.firstChild.append(el('small',`占用 ${held}`));
    tab.title=`${label} · 查看用量`;tab.setAttribute('aria-label',tab.title);
    const hint=$('sessionUsage')?.querySelector('small');if(hint)hint.textContent=label
  }
  function watchWallet(){
    let timer;
    const refresh=()=>{
      clearTimeout(timer);
      if(!document.hidden&&app.token&&app.state)timer=setTimeout(()=>{
        if(!document.hidden&&app.token)void wallet.refresh()
      },120)
    };
    window.addEventListener('focus',refresh);
    document.addEventListener('visibilitychange',refresh)
  }
  function pilotDesk(){
    const tab=button('',()=>wallet.open());tab.id='walletTab';tab.setAttribute('aria-live','polite');$('account').before(tab);
    watchWallet();
    const top=$('desk').querySelector('.deskTop');
    top.querySelector('.eyebrow').replaceChildren(el('b','默认推荐'),el('span','本机标注'));
    top.querySelector('h1').textContent='通用 GBC';
    top.querySelector('p').textContent='批量生成整图描述、物体框和关系，核对后下载。';
    $('deskUpload').replaceChildren(icon('upload'),'上传图片');
    const price=el('small');price.id='unitPrice';top.append(price);
    $('desk').querySelector('.services .bar span').textContent='通用 GBC 无需连接';
    modes.kt='DeepSeek';settingsTabs[0][1]='模型';settingsTabs[2][1]='账户';
    if(edge){
      settingsTabs.splice(1,1);$('entry').querySelector('.localNote').replaceChildren(icon('lock'),'仅限受邀成员');
      $('entry').setAttribute('aria-label','登录暗房')
    }
  }

  // Defer media reads until the user opens an album; keep the cursor across visits to home.
  function workspace(){
    $('desk').hidden=true;$('stage').hidden=false;homeTab.classList.remove('active');
  }
  async function openTab(action){
    if(!app.rows.length)await loadAsset(app.state.assets[0]||guest);
    // Only a successfully rendered view leaves the home desk.
    return action()
  }
  wire('libraryTab',()=>openTab(libraryView));wire('graphTab',()=>openTab(openGraph));
  wire('chatTab',()=>openTab(()=>enterChat()));

  function connection(name,subtitle,type,caption,active){
    const b=choice(name,subtitle,type==='model'?'model':'plug',()=>settings(type));
    b.id='open-'+type;b.append(el('span',caption,active?'lamp live':'lamp'));return b
  }
  function links(mcp){
    const kt=app.state.kt_enabled;
    const status=pilot&&app.state.user.admin?'已配置':'已授权';
    $('links').replaceChildren(
      pilot?connection('DeepSeek','可选 · 自定义 Flow','model',kt?status:'未开启',false):connection('模型 API','用 KT 对话整理素材','model',kt?'已开启':'未开启',kt),
      connection('MCP','连接外部助手','mcp',!mcp?'查看状态':mcp.active?mcp.last_used_at?'已使用':'待验证':'未连接',mcp?.active&&mcp.last_used_at));
    if(pilot&&edge)$('open-mcp').remove();
  }
  async function home(){
    await sync();
    $('entry').hidden=$('stage').hidden=true;$('desk').hidden=false;html.classList.add('signed');
    $('desk').scrollTop=0;homeTab.classList.add('active');
    for(const id of ['chatTab','libraryTab','graphTab'])$(id).classList.remove('active');
    if(pilot){
      const {wallet,user}=app.state;
      $('account').title=`${user.username} · 账户与设置`;
      const adminLabel=$('account').querySelector('span');adminLabel.textContent=user.admin&&!edge?'邀请与设置':'设置';
      $('account').setAttribute('aria-label',adminLabel.textContent);
      $('unitPrice').textContent=`新标注 ${wallet.prices.gbc} 点 / 张 · 复用、失败和下载不扣点`;
    }
    const recent=$('recentList');recent.replaceChildren();
    for(const a of app.state.assets.slice(0,5)){
      const b=choice(a.name,`${a.images} 项 · ${a.generated?'核对标注':'打开图库'}`,a.generated?'compare':'album',()=>openCollection(a));
      b.append(icon('right'));
      if(pilot&&a.generated){
        const row=el('div','','recentOutput');row.append(b,batchDownload(a.id,a.images));recent.append(row)
      }else recent.append(b)
    }
    if(!recent.children.length){
      const empty=choice('添加第一批图片',pilot?'每批最多 20 张 · JPG、PNG、WebP':'支持 JPG、PNG、WebP，标注文件可选。','upload',batchImages);
      empty.classList.add('emptyAlbum');recent.append(empty)
    }
    $('localState').textContent=app.state.gbc_local?'本机标注已配置，无需以上连接。':'本机标注未配置，仍可查看已有标注。';
    if(pilot){
      $('localState').hidden=!!app.state.gbc_local;
      if(!$('localState').hidden)$('localState').textContent='本机标注暂不可用，仍可导入或下载已有标注。';
    }
    links(await (pilot&&edge?null:api('/site/mcp').catch(()=>null)));
  }

  // Retry-After drives the countdown, never an automatic retry of a write.
  function failure(note,e,controls){
    note.className='problem';note.textContent=e.message;
    if(!(e.retryAfter>0))return;
    const until=Date.now()+1000*e.retryAfter;
    const buttons=[...controls.querySelectorAll('button:not(:disabled)')];
    buttons.forEach(b=>b.disabled=true);
    function tick(){
      if(!note.isConnected)return;
      const left=Math.ceil((until-Date.now())/1000);
      if(left>0){note.textContent=`${e.reason} ${left} 秒后可重试。`;setTimeout(tick,1000)}
      else{buttons.forEach(b=>b.disabled=false);note.textContent='现在可以重试。'}
    }
    tick()
  }
  function conceal(show=false){
    $('password').type=show?'text':'password';$('reveal').setAttribute('aria-pressed',String(show));
    $('reveal').setAttribute('aria-label',show?'隐藏密码':'显示密码')
  }
  $('reveal').onclick=()=>conceal($('password').type==='password');
  wire('retryEntry',boot);
  async function boot(){
    if(location.hash)history.replaceState(null,'',location.pathname);
    const note=$('authNote'),form=$('entryForm'),pass=$('password'),submit=$('enter');
    note.textContent='';$('retryEntry').hidden=form.hidden=true;
    try{
      const status=await api('/auth/status'),{configured,authenticated}=status;
      if(status.pilot&&!pilot){pilot=true;html.classList.add('pilot');pilotDesk()}
      if(authenticated){app.token=true;await home();return}
      if(pilot)return pilotEntry(configured?'login':'setup');
      $('entryTitle').textContent=configured?'欢迎回来':'创建本机工作区';
      $('entryHint').textContent=configured?'输入密码，继续整理你的素材。':'只需设置一个密码，不用工作区码。';
      pass.autocomplete=configured?'current-password':'new-password';pass.minLength=configured?1:15;
      $('passHint').textContent=configured?'仅在自己的设备上登录，会话有效期 7 天。':'15–128 个字符，可用一句易记的中文长句。';
      const label=configured?'登录':'创建并进入';submit.replaceChildren(label,icon('right'));
      form.hidden=false;if(innerWidth>680)pass.focus();
      form.onsubmit=event=>{event.preventDefault();if(submit.disabled)return;
        task(async()=>{
          submit.disabled=pass.disabled=true;conceal();note.textContent='';submit.textContent=configured?'正在登录…':'正在创建…';
          try{
            const result=await api(configured?'/auth/login':'/auth/setup',{password:pass.value});
            if(!result.authenticated)return boot();
            app.token=true;pass.value='';await home()
          }catch(e){
            if(e.status===409){await boot();return}
            pass.disabled=submit.disabled=false;pass.focus();pass.select();failure(note,e,form);
            if(app.token)$('retryEntry').hidden=false;
          }finally{submit.replaceChildren(label,icon('right'));pass.disabled=false;if(!note.textContent)submit.disabled=false}
        })
      }
    }catch(e){$('entryTitle').textContent='暂时无法进入';$('retryEntry').hidden=false;failure(note,e,$('entry'))}
  }

  function pilotEntry(mode){
    const form=$('entryForm'),name=$('username'),pass=$('password'),invite=$('invite'),note=$('authNote');
    const login=mode==='login',register=mode==='register',change=$('switchEntry'),submit=$('enter');
    const label=login?'登录':register?'注册并进入':'创建管理员';
    form.hidden=$('pilotIdentity').hidden=name.disabled=false;
    $('entryTitle').textContent=login?'欢迎回来':register?'受邀注册':'创建首位管理员';
    $('entryHint').textContent=login?'登录暗房，继续整理你的素材。':register?'使用管理员发放的一次性邀请码。':'本机首次设置。此账户可邀请成员和分配点数。';
    $('userHint').hidden=login;name.spellcheck=false;
    $('inviteField').hidden=invite.disabled=!register;
    form.querySelector('label[for=password]').textContent=login?'密码':'设置密码';
    pass.autocomplete=login?'current-password':'new-password';pass.minLength=login?1:15;
    $('passHint').textContent=login?'':'15–128 个字符，可用一句易记的中文长句。';
    change.hidden=mode==='setup';change.textContent=login?'有邀请码？受邀注册':'已有账户？返回登录';
    change.onclick=()=>task(()=>pilotEntry(login?'register':'login'));
    conceal();invite.value=pass.value=note.textContent='';submit.replaceChildren(label,icon('right'));
    if(innerWidth>680)name.focus();
    form.onsubmit=e=>{e.preventDefault();if(submit.disabled)return;
      task(async()=>{
        const data={username:name.value.trim(),password:pass.value};
        if(!/^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$/.test(data.username)){
          note.className='problem';note.textContent=$('userHint').textContent;name.focus();return
        }
        if(register)data.invite=invite.value.trim();
        conceal();note.textContent='';submit.textContent=login?'正在登录…':'正在创建…';
        const controls=[...form.querySelectorAll('button:not(:disabled),input:not(:disabled)')];
        controls.forEach(b=>b.disabled=true);
        let error;
        try{
          const result=await api('/auth/'+mode,data);
          invite.value=pass.value='';
          if(!result.authenticated)return boot();
          app.token=true;await home()
        }catch(e){error=e}
        finally{controls.forEach(b=>b.disabled=false);submit.replaceChildren(label,icon('right'))}
        if(!error)return;
        if(app.token||mode==='setup'&&error.status===409)return boot();
        failure(note,error,form)
      })
    }
  }

  // Settings reuse the studio dialog and its focus trap. Discard secret material on close.
  const settingsTabs=[['model','模型 API','model'],['mcp','MCP','plug'],['session','登录','user']];
  async function settings(tab='model'){
    if(pilot&&edge&&tab==='mcp')return;
    const body=modal('设置'),bar=el('div','','settingTabs'),page=el('div','','settingPage');
    $('modal').className='settings';$('modal').scrollTop=0;
    for(const [id,title,ico] of settingsTabs){
      const b=button(title,()=>settings(id),id===tab?'active':'',ico);b.dataset.section=id;
      b.disabled=id!==tab;b.setAttribute('aria-pressed',String(id===tab));bar.append(b)
    }
    const loading=el('p','正在读取设置，完成后可切换页签…');loading.setAttribute('role','status');
    body.append(bar,page);bar.querySelector('.active').focus();page.append(loading);
    try{
      if(tab==='model'&&pilot)hostedPage(page,app.state.user.admin?await api('/kt/settings'):null);
      else if(tab==='model')modelPage(page,await api('/kt/settings'));
      else if(tab==='mcp')await mcpPage(page);
      else if(pilot)sessionPage(page);
      else{
        page.replaceChildren(el('h2','本机工作区'),el('p','已登录。退出后需用工作区密码登录，素材和流程会保留。退出不会撤销 MCP 连接。'),
          button('退出登录',async()=>{await api('/auth/logout',null,'POST');location.reload()},'outline','exit'))
      }
    }catch(e){page.replaceChildren(el('p','无法读取设置。'),button('重新加载',()=>settings(tab),'outline','replace'));failure($('errors'),e,page)}
    finally{for(const b of bar.children)b.disabled=false}
  }
  function notice(){const n=el('div','','notice');n.setAttribute('role','status');return n}
  function report(note,text){note.className='notice';note.textContent=text}
  async function pending(root,note,label,fn){
    const controls=root.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)');
    controls.forEach(b=>b.disabled=true);report(note,label);
    let error;
    try{await fn()}catch(e){error=e}
    finally{controls.forEach(b=>b.disabled=false)}
    if(error){failure(note,error,root);note.scrollIntoView({block:'nearest'})}
  }
  function confirmAction(root,label,question,run){
    const ask=el('div','','checkAction');
    const cancel=button('取消',()=>{ask.remove();root.hidden=false;root.querySelector('button')?.focus()});
    const yes=button(label,()=>{ask.remove();root.hidden=false;return run()},'danger outline');
    ask.append(el('p',question),cancel,yes);root.hidden=true;root.after(ask);cancel.focus()
  }
  function sessionPage(page){
    const {username,admin}=app.state.user;
    const bar=el('div','','bar'),form=el('form'),details=el('details'),note=notice();
    bar.append(el('h2',username),el('small',admin?'管理员':'成员'));
    const usage=choice('我的用量','','history',()=>wallet.open());usage.id='sessionUsage';
    page.replaceChildren(bar,usage);setPoints(app.state.wallet.available);
    if(admin&&!edge){
      const manage=choice('邀请与管理成员','发放邀请码、分配点数与并发','user',()=>wallet.admin());manage.id='adminTab';page.append(manage)
    }
    const field=(label,id,autocomplete)=>{
      const row=el('label',label),input=el('input');input.id=id;input.type='password';input.autocomplete=autocomplete;
      input.maxLength=128;input.required=true;row.append(input);form.append(row);return input
    };
    const old=field('当前密码','oldPassword','current-password'),next=field('新密码','newPassword','new-password');
    next.minLength=15;next.placeholder='15–128 个字符';
    const submit=el('button','保存新密码','primary');submit.type='submit';form.append(submit,note);
    form.onsubmit=e=>{e.preventDefault();task(()=>pending(form,note,'正在更改…',async()=>{
      await api('/auth/password',{old_password:old.value,new_password:next.value});form.reset();report(note,'已更改密码。')
    }))};
    details.append(el('summary','更改密码'),form);
    const logout=button('退出登录',async()=>{
      await api('/auth/logout',null,'POST');resetMediaBatch();location.reload()
    },'outline','exit');logout.id='logout';
    page.append(details,logout);if(!edge)page.append(el('small','退出登录不会撤销 MCP 连接。'))
  }
  function hostedPage(page,config,message=''){
    const heading=el('div','','bar'),active=app.state.kt_enabled;
    const label=config?(config.source==='installed'?'站主自用':'已配置'):'已授权';
    heading.append(el('h2','DeepSeek · 对话规划'),el('span',active?label:'未开启','lamp'));
    page.replaceChildren(heading);
    if(!config&&!active){
      page.append(el('p','站点暂未授权对话规划。通用 GBC 无需模型设置。','guideSteps'));return
    }
    const scope=threaded?'发送本次文字、步骤类型和统计。选择连续聊后，本页这条对话还会自动附最近最多 6 轮问答。':'仅外发本次文字、步骤类型和统计。';
    page.append(el('p',`${scope}生成可执行 Flow 扣 ${app.state.wallet.prices.deepseek} 点，澄清或无结果不扣点，但计入频率。`));
    if(!config){page.append(el('small','模型由站点托管，密钥由管理员维护。','guideSteps'));return}
    const form=el('form'),note=notice(),actions=el('div','','actions');
    const check=(root,id,label,checked)=>{
      const row=el('label',label,'toggle'),input=el('input');input.id=id;input.type='checkbox';input.checked=checked;
      row.prepend(input);root.append(row);return input
    };
    const source=el('select');source.id='hostedSource';source.setAttribute('aria-label','模型来源');
    source.add(new Option('本机 OC Go · 仅站主自用','installed'));source.add(new Option('站点托管 · DeepSeek API','site'));source.value=config.source;
    form.append(source);const direct=el('div'),keyLabel=el('label','站点 API 密钥'),key=el('input');
    key.id='siteKey';key.type='password';key.autocomplete='off';key.spellcheck=false;
    key.placeholder=config.has_key&&config.source==='site'?'已保存 · 留空沿用':'仅录入已获授权的 API 密钥';
    keyLabel.append(key);direct.append(keyLabel);
    const share=check(direct,'allowMembers','已获多人使用授权，允许站内成员使用',config.share);
    form.append(direct);
    const enabled=check(form,'enableHosted','启用对话规划',config.enabled);
    const remove=el('small','保存后将移除原站点密钥，成员将无法使用托管模型。','problem');form.append(remove);
    const test=button('测试已保存连接',()=>confirmAction(actions,'确认测试','向已保存的服务发送固定测试文字？可能产生服务商费用。',()=>pending(form,note,'正在测试…',async()=>{
      await api('/kt/settings/test',{consent:true,key:crypto.randomUUID()});report(note,'连接成功。')
    })),'outline');
    test.disabled=!config.enabled;
    source.onchange=()=>{
      direct.hidden=key.disabled=source.value!=='site';remove.hidden=!direct.hidden||config.source!=='site';
      if(direct.hidden){share.checked=false;key.value=''}
    };
    source.onchange();
    form.oninput=()=>{test.disabled=true;report(note,'')};
    const save=el('button','保存设置','primary');save.type='submit';actions.append(save,test);
    form.onsubmit=e=>{e.preventDefault();task(()=>pending(form,note,'正在保存…',async()=>{
      const data={source:source.value,enabled:enabled.checked,share:source.value==='site'&&share.checked};
      if(data.source==='site'&&key.value.trim())data.api_key=key.value.trim();
      const saved=await api('/kt/settings',data);key.value='';
      if(threaded){app.state.kt_route=null;await sync()}
      updateModel(saved);hostedPage(page,saved,'已保存。')
    }))};
    report(note,message);form.append(actions,note);page.append(form)
  }
  function modelPage(page,config,message=''){
    const form=el('form'),note=notice(),actions=el('div','','actions');
    page.replaceChildren(el('h2','KT 原生对话'),el('p','连接兼容 OpenAI 的服务。用于对话和规划，不影响本机图片标注。'),form);
    const field=(label,name,value,hint)=>{
      const l=el('label',label),input=el('input');input.id=name;input.value=value||'';input.placeholder=hint;
      input.type=name==='api_key'?'password':name==='base_url'?'url':'text';input.spellcheck=false;input.autocomplete='off';
      input.required=name!=='api_key';l.append(input);form.append(l);return input
    };
    const url=field('服务地址','base_url',config.base_url,'https://api.example.com/v1');
    const model=field('模型名称','model',config.model,'填写服务商提供的模型名');
    const key=field('API 密钥','api_key','','粘贴 API 密钥');
    const local=el('label','本机服务无需密钥','toggle'),noKey=el('input'),warning=el('small','保存后将替换原密钥。');
    noKey.type='checkbox';noKey.id='no_key';local.prepend(noKey);form.append(local,warning);
    let address;
    function keyMode(){
      const base=url.value.trim().replace(/\/+$/,''),same=base===config.base_url;
      const port=/^http:\/\/(?:127\.0\.0\.1|localhost):(\d{1,5})(?:\/|$)/i.exec(base)?.[1];
      local.hidden=!port||+port>65535||+port===0;
      if(base!==address){
        if(address)key.value='';
        address=base;noKey.checked=!local.hidden&&same&&config.configured&&!config.has_key;
      }
      noKey.disabled=local.hidden;
      key.disabled=!local.hidden&&noKey.checked;
      warning.hidden=!key.disabled||!config.has_key;
      key.placeholder=key.disabled?'无需密钥':same&&config.has_key?'已保存 · 留空沿用':!same&&config.configured?'更改地址后需重新填写':'粘贴 API 密钥';
      key.required=!key.disabled&&!(same&&config.has_key)
    }
    url.oninput=noKey.onchange=keyMode;keyMode();
    const toggle=el('label','启用 KT 对话','toggle'),enabled=el('input');enabled.type='checkbox';enabled.checked=!config.configured||config.enabled;toggle.prepend(enabled);
    const apply=async(test=false)=>{
      keyMode();if(!form.reportValidity())return;
      const data={base_url:url.value.trim(),model:model.value.trim(),enabled:enabled.checked};
      if(key.disabled)data.no_key=true;
      else if(key.value.trim())data.api_key=key.value.trim();
      return pending(form,note,test?'正在测试连接…':'正在保存…',async()=>{
        if(test){await api('/kt/settings/test',data);report(note,'连接成功。测试不会保存配置。');return}
        const saved=await api('/kt/settings',data);updateModel(saved);modelPage(page,saved,saved.enabled?'已保存。在对话中发送需求即可使用。':'已保存，KT 对话已停用。')
      })
    };
    const save=el('button','保存设置','primary');save.type='submit';
    actions.append(save,button('测试连接',()=>apply(true),'outline'));
    if(config.configured)actions.append(button('移除',()=>confirmAction(actions,'确认移除','删除已保存的地址、模型和密钥？',()=>pending(form,note,'正在移除…',async()=>{
      const saved=await api('/kt/settings',null,'DELETE');updateModel(saved);modelPage(page,saved,'已移除模型配置。')
    })),'danger'));
    form.onsubmit=e=>{e.preventDefault();task(()=>apply())};form.oninput=()=>{if(!save.disabled)report(note,'')};
    report(note,message);form.append(toggle,el('small','测试和对话会请求该服务，可能计费。对话发送需求、近期对话和步骤信息，不传图片。'),actions,note)
  }
  function updateModel(config){
    app.state.kt_enabled=config.enabled;
    if(app.rows.length){
      if(!demo())app.mode=config.enabled?'kt':'guide';
      app.keepInput=true;
      if(app.tab==='chat')useContext(snapshot());
      dock();renderChat()
    }
    if(!$('desk').hidden)linksFromServer()
  }
  async function linksFromServer(){links(await (pilot&&edge?null:api('/site/mcp').catch(()=>null)))}

  async function mcpPage(page){
    const [state,{assets}]=await Promise.all([api('/site/mcp'),api('/headless/grants'),sync()]);
    const member=pilot&&!app.state.user.admin;
    const panel=el('div','','connectionPanel'),grantList=el('div','','grantList');
    const status=el('div','','bar'),actions=el('div','','actions'),note=notice(),copyBox=el('div','','copyBox');
    const stamp=seconds=>new Date(seconds*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
    let issued;
    const draw=(data,config)=>{
      issued=config?{at:data.issued_at,config}:null;
      const active=data.active,used=active&&data.last_used_at;
      if(!$('desk').hidden)links(data);
      status.replaceChildren(el('h2',pilot?member?'同机配置模板':'同机快速配置':'连接外部助手'),el('span',!active?'未连接':used?'已使用':'待验证',used?'lamp live':'lamp'));
      const detail=!active?'生成一份 24 小时有效的配置，只需复制一次。':(used?'最近使用 '+stamp(data.last_used_at):'尚未收到客户端请求')+' · '+stamp(data.expires_at)+' 到期';
      copyBox.replaceChildren();actions.replaceChildren();
      const change=(method)=>pending(panel,note,method==='POST'?'正在生成…':'正在撤销…',async()=>{
        const {config,...result}=await api('/site/mcp',null,method);draw(result,config);
        report(note,config?'已生成。关闭设置或切换分区后需换发才能再次复制。':'已撤销连接。原有素材授权仍保留。')
      });
      if(config){
        const copy=button(member?'复制 JSON 模板':'复制 JSON',async()=>{
          const text=JSON.stringify(config,null,2);
          try{await navigator.clipboard.writeText(text);report(note,'已复制。仅粘贴到可信客户端，导入后请清理剪贴板。')}
          catch{
            report(note,'浏览器禁止自动复制。请手动复制选中的配置，注意保密。');
            const box=el('textarea');box.value=text;box.readOnly=true;box.setAttribute('aria-label','一次性配置');copyBox.replaceChildren(box);box.select();box.onblur=()=>box.remove()
          }
        },'primary','copy');copy.id='copyConfig';actions.append(copy)
      }
      if(!active)actions.append(button(member?'生成配置模板':'生成连接配置',()=>change('POST'),'primary','plug'));
      else{
        actions.append(button('换发',()=>confirmAction(actions,'确认换发','旧配置会立即失效。换发后请替换客户端中的 jjryhub 配置。',()=>change('POST')),'outline','replace'),
          button('撤销',()=>confirmAction(actions,'确认撤销','停止客户端后续访问？已取走的内容无法收回。',()=>change('DELETE')),'danger'))
      }
      panel.replaceChildren(status,el('p',detail),actions,copyBox,note);
    };
    draw(state);
    const how=el('div','','guideSteps'),refresh=button('刷新状态',async()=>{
      await pending(panel,note,'正在检查…',async()=>{const current=await api('/site/mcp');draw(current,current.active&&current.issued_at===issued?.at?issued?.config:null);report(note,current.active&&current.last_used_at?'客户端已使用连接。':'还没有有效调用。')})
    },'','replace');
    if(pilot){
      how.append(el('b','仅用于可信的同机助手'));
      if(member)how.append(el('p','向管理员获取 bridge.py。使用 Python 3.10+、mcp 和 httpx，把模板中的 python 和 bridge.py 换成可信的本机绝对路径。仅在已备好脚本和依赖的可信目录运行，不会自动安装。'));
      else how.append(el('p','配置含本机路径和访问凭据，请勿外传。'));
      how.append(el('p','导入后调用 list_batches 验证。撤销不能删除已领取的副本。'),refresh)
    }
    else how.append(el('b','在同机客户端使用'),el('p','① 打开 MCP 服务 → 导入 JSON，启用或重启。已有其他服务时只合并 jjryhub 项。'),el('p','② 请助手调用 list_batches 验证，再用 run_annotations 处理，get_annotations 查看结果。'),refresh);
    page.replaceChildren(panel,how,el('h3','素材授权'),el('small',pilot?'示例默认可读。授权整批标注和结果，不含图片。工作包需另行共享。':'示例默认可读。此处授权整批标注和结果，不含图片。含图工作包需在交付时另行授权。'),grantList);
    for(const a of app.state.assets.filter(a=>!a.example)){
      const row=el('div','','grantRow'),bar=el('div','','bar'),info=notice();let granted=assets.includes(a.id);
      const toggle=()=>pending(row,info,'正在更新…',async()=>{
        await api('/headless/grants/'+a.id,null,granted?'DELETE':'POST');granted=!granted;render();report(info,granted?'已授权此批标注。':'已撤回。已取走的内容无法收回。')
      });
      function render(){bar.replaceChildren(el('span',a.name),button(granted?'撤回':'授权',()=>granted?toggle():confirmAction(bar,'确认授权',`允许持有连接配置的助手读取「${a.name}」整批标注文字和处理结果？`,toggle),'outline'))}
      render();row.append(bar,info);grantList.append(row)
    }
    if(!grantList.children.length)grantList.append(el('small','添加图片后可在这里授权。'))
  }
  return {boot,workspace,settings,setPoints,get pilot(){return pilot}}
})();

'use strict';
// Pilot only. Use the studio's single dialog; a late response must never reopen it.
window.wallet=(()=>{
  const fmt=n=>n.toLocaleString('zh-CN');
  const date=at=>new Date(at*1000).toLocaleString('zh-CN',{hour12:false});
  const stack=(cls,...parts)=>{const box=el('div','',cls);box.append(...parts);return box};
  const row=(...parts)=>stack('wkRow',...parts);
  const note=text=>{const p=el('p',text,'wkNote');p.setAttribute('role','status');return p};
  const live=page=>page.isConnected&&$('modal').open;
  function screen(title,...parts){
    const body=modal(title),dialog=$('modal'),page=stack('wkPage',...parts);
    dialog.className='walletDialog';body.append(page);dialog.scrollTop=0;
    $('dismiss').focus({preventScroll:true});
    return page
  }
  function failed(page,error,reload){
    if(live(page))page.replaceChildren(el('p',error.message,'wkWarn'),button('重新读取',reload,'outline','replace'))
  }

  let latest=0;
  async function refresh(){
    if(!window.site?.pilot||!app.token||!app.state?.wallet)return;
    const page=$('body').querySelector('.wkMine'),seq=++latest,space=app.state.space;
    try{
      const w=await api('/wallet');
      if(seq!==latest||!app.token||space!==app.state?.space)return;
      const {history,...summary}=w;
      Object.assign(app.state.wallet,summary);
      app.state.remaining=w.available;
      site.setPoints(w.available,w.held);
      if(page&&live(page))render(page,w)
    }catch(e){
      // Never report a completed job as failed because a background read failed.
      if(page&&seq===latest)failed(page,e,open)
    }
  }
  const titles={initial:'初始点数',adjust:'管理员调额',concurrency:'并发上限',gbc:'通用 GBC',deepseek:'DeepSeek 规划',deepseek_test:'连接测试'};
  const results={success:'已完成',partial:'部分成功',held:'预占中',failed:'失败',no_plan:'无提案',unknown:'结果未知'};
  function record(r){
    let title=titles[r.action]||'点数变动';
    if(r.action==='gbc')title+=` · ${fmt(r.qty)} 张`;
    if(r.action==='concurrency')title+=` · ${fmt(r.qty)} 个`;
    const label=results[r.result]||'待核对';
    const amount=r.delta?`${r.delta>0?'+':''}${fmt(r.delta)} 点`:'未扣点';
    const status=el('span',label,r.result==='held'?'wkWarm':'');
    const item=row(stack('',el('b',title),status,el('small',date(r.at))),
      stack('wkAmount',el('b',amount,r.delta>0?'wkGood':''),el('small',`余额 ${fmt(r.balance)} 点`)));
    item.classList.add('wkEntry');return item
  }
  function stat(label,n){return stack('',el('small',label),el('strong',fmt(n)))}
  async function open(){
    if(!window.site?.pilot||!app.token||!app.state?.wallet)return;
    const page=screen('我的点数',note('正在读取用量…'));
    page.classList.add('wkMine');
    return refresh()
  }
  function render(page,w){
      const summary=stack('wkSummary',stat('可用点数',w.available),stat('占用中',w.held),stat('累计使用',w.used));
      const rules=stack('wkRules',
        row(el('b','通用 GBC · 新生成'),el('span',`${w.prices.gbc} 点 / 张`)),
        row(el('b','DeepSeek · 交付可执行 Flow'),el('span',`${w.prices.deepseek} 点 / 次`)),
        el('p','先预占，再按实际用量扣点。缓存复用、失败、无提案、普通流程和导出不扣点。站内试用，不涉及收付款。'));
      page.replaceChildren(summary,row(el('small',`余额 ${fmt(w.balance)} 点（含占用） · 并发 ${w.active}/${w.concurrency}`),button('刷新',open,'','replace')),
        rules,row(el('h3','用量明细'),el('small',`最近 ${w.history.length} 条`)),
        ...w.history.map(record));
      if(!w.history.length)page.append(el('p','暂无用量记录。'))
  }

  // Confirm on a separate screen: no nested dialogs, hidden defaults or implicit Enter submits.
  function confirm(title,description,label,path,payload,back,done,danger=false){
    const cancel=button('返回修改',back,'outline');
    const send=button(label,async()=>{
      send.disabled=cancel.disabled=true;
      page.append(note('正在提交，请稍候…'));
      let data;
      try{data=await api(path,payload)}catch(e){
        if(live(page))page.replaceChildren(el('p',e.message,'wkWarn'),button('返回核对账户',()=>admin(),'outline'));
        return
      }
      if(live(page))await done(data)
    },danger?'wkDanger':'primary');
    const page=screen(title,el('p',description,'wkReview'),row(cancel,send));cancel.focus()
  }
  function field(label,id,hint,value=''){
    const wrap=el('label',label),input=el('input');
    Object.assign(input,{id,inputMode:'numeric',placeholder:hint,value,autocomplete:'off'});
    wrap.append(input);return wrap
  }
  function number(id,min){
    const input=$(id),value=input.value.trim();
    if(!/^\d+$/.test(value)||Number(value)<min||Number(value)>1000000){
      input.focus();throw Error(`请输入 ${min} 至 1,000,000 之间的整数。`)
    }
    return Number(value)
  }
  function invite(value=''){
    screen('邀请新成员',el('p','邀请码 24 小时内有效，仅限一人注册。初始点数在注册时发放。'),
      field('初始点数','wkCredits','0 至 1,000,000',value),
      row(button('返回账户',()=>admin(),'outline'),button('核对邀请',()=>{
        const credits=number('wkCredits',0);
        confirm('核对邀请',`生成一个 24 小时内有效的一次性邀请码，注册后发放 ${fmt(credits)} 点。`,
          '生成邀请码','/admin/invites',{credits},()=>invite(credits),data=>issued(data,credits))
      },'primary')));
    $('wkCredits').focus()
  }
  function issued(data,credits){
    const code=el('input'),msg=note('仅在这里显示一次，请单独发给受邀人。');
    Object.assign(code,{value:data.invite,readOnly:true,autocomplete:'off',id:'wkCode'});
    code.setAttribute('aria-label','一次性邀请码');code.onclick=()=>code.select();
    const copy=button('复制邀请码',async()=>{
      try{await navigator.clipboard.writeText(code.value);msg.textContent='已复制邀请码。请妥善保管。'}
      catch{code.select();msg.textContent='未能自动复制，已选中邀请码，请手动复制。'}
    },'primary');
    screen('邀请码已生成',el('p',`初始 ${fmt(credits)} 点 · ${date(data.expires_at)} 前可用一次`),code,msg,
      row(button('完成',()=>admin(),'outline'),copy));copy.focus()
  }
  function balance(w){return `可用 ${fmt(w.available)} · 占用 ${fmt(w.held)} · 并发 ${w.active}/${w.concurrency}`}
  function userRow(user){
    const state=user.admin?'管理员':user.disabled?'已停用':'正常';
    const line=row(stack('',row(el('b',user.username),el('span',state,user.disabled?'wkWarn':'wkGood')),
      el('small',balance(user.wallet))),button('管理',()=>edit(user),'outline'));
    line.classList.add('wkUser');return line
  }
  async function admin(message=''){
    if(!window.site?.pilot||!app.state?.user?.admin)return;
    const page=screen('账户管理',note('正在读取账户…'));
    try{
      const {users}=await api('/admin/users');if(!live(page))return;
      const list=stack('wkList');
      page.replaceChildren(row(el('h3',`全部账户 · ${users.length}`),button('邀请新成员',()=>invite(),'primary','plus')));
      if(message)page.append(note(message));
      if(users.length>5){
        const search=el('input');search.type='search';search.placeholder='搜索用户名';search.setAttribute('aria-label','搜索用户名');
        search.oninput=()=>{
          const matches=users.filter(u=>u.username.toLowerCase().includes(search.value.trim().toLowerCase()));
          list.replaceChildren(...matches.map(userRow));if(!matches.length)list.append(el('p','没有匹配的账户。'))
        };
        page.append(search)
      }
      list.append(...users.map(userRow));page.append(list)
    }catch(e){failed(page,e,()=>admin())}
  }
  function edit(user,delta='',limit=user.wallet.concurrency){
    const {username,space,wallet:w,disabled}=user,path=`/admin/users/${encodeURIComponent(space)}/`;
    const done=()=>{if(space===app.state.user.space)refresh();return admin(`${username} 的账户已更新。`)};
    const back=()=>edit(user);
    const select=el('select');select.id='wkLimit';
    for(let n=1;n<=4;n++)select.append(new Option(`最多 ${n} 个任务`,n));
    select.value=limit;
    const label=el('label','并发上限');label.htmlFor=select.id;
    const change=button('调整并发',()=>{
      const n=Number(select.value);
      confirm('核对并发',`将 ${username} 的并发上限从 ${w.concurrency} 改为 ${n}。实际并发仍受本机资源限制。`,
        '确认调整',path+'concurrency',{limit:n},()=>edit(user,'',n),done)
    },'outline');
    select.onchange=()=>{change.disabled=Number(select.value)===w.concurrency};select.onchange();
    function adjust(sign){
      const amount=number('wkDelta',1),value=sign*amount;
      if(w.available+value<0)throw Error('回收点数不能超过当前可用点数。');
      const verb=value>0?'增加':'回收';
      confirm('核对点数',`为 ${username} ${verb} ${fmt(amount)} 点。按当前可用点数估算：${fmt(w.available)} → ${fmt(w.available+value)} 点。`,
        '确认'+verb,path+'adjust',{delta:value,key:crypto.randomUUID()},()=>edit(user,amount),done,value<0)
    }
    const page=screen('管理账户',row(el('b',username),button('全部账户',()=>admin(),'','left')),
      el('small',balance(w)),field('调整点数','wkDelta','输入正整数，最多 1,000,000',delta),
      row(button('回收点数',()=>adjust(-1),'outline'),button('增加点数',()=>adjust(1),'primary')),
      label,row(select,change));
    if(!user.admin){
      const verb=disabled?'恢复':'停用';
      const hint=disabled?'恢复后需重新登录，原 MCP 连接不会恢复。':'停用将退出该账户并撤销 MCP 连接，保留点数和数据。';
      page.append(stack('wkStatus',el('small',hint),button(verb+'账户',()=>confirm(verb+'账户',
        `确定${verb} ${username}？${hint}`,'确认'+verb,path+'status',{disabled:!disabled},back,done,!disabled),
        disabled?'outline':'outline wkWarn')))
    }
  }
  return Object.freeze({open,admin,refresh})
})();

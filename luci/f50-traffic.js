'use strict';
'require view';
'require rpc';
'require dom';

const status = rpc.declare({object:'f50.center',method:'traffic'});
const save = rpc.declare({object:'f50.center',method:'save_traffic',params:['data']});
const devices = rpc.declare({object:'f50.center',method:'overview',params:['date']});
const routeLabels = {none:'仅流控',system:'系统默认',direct:'WAN 直连'};
const days = ['周一','周二','周三','周四','周五','周六','周日'];

function field(label, control) {
	control.setAttribute('aria-label',label);
	return E('label',{'class':'fc-field'},[E('span',{},label),control]);
}

function input(attrs) {
	return E('input',attrs);
}

function button(text, action, primary) {
	const result = E('button',{type:'button','class':'fc-button'+(primary?' fc-primary':'')},text);
	result.addEventListener('click',action);
	return result;
}

function select(entries, value) {
	const result = E('select',{},entries.map(([key,label])=>E('option',{value:key},label)));
	result.value=value;
	return result;
}

function unwrap(response) {
	if (!response || response.error)
		throw new Error(response?.error || '服务未响应');
	return response;
}

function display(data, inventory) {
	let current = data;
	let rules = data.rules.slice();
	let editing = -1;
	let changed = false;
	const labels = Object.fromEntries(inventory.devices.map(row=>[row.mac,row.alias || row.name || row.ipv4 || row.mac]));
	const list = E('tbody');
	const formPlace = E('section',{'class':'fc-panel ft-editor',hidden:''});
	const notice = E('p',{'class':'fc-muted',role:'status'});
	const outlet = E('div',{'class':'fc-summary ft-outlets'});
	const tableTitle = E('p',{'class':'fc-muted'});
	const store = button('应用全部规则',submit,true);

	function renderOutlets() {
		const options = [
			['系统默认','沿用系统路由',current.settings.adapter ? '检测到 '+current.settings.adapter : '使用系统出口策略'],
			['WAN 直连',current.settings.direct?'可用':'不可用',
				[current.settings.network,current.settings.device,current.settings.dns].filter(Boolean).join(' · ') || '暂无可核实的直连路径'],
			['监控接口',String(current.settings.interfaces.length),current.settings.interfaces.join(' / ')||'暂无 AP']
		];
		dom.content(outlet,options.map(([label,value,hint])=>E('article',{'class':'fc-card'},[
			E('span',{},label),E('strong',{},value),E('small',{},hint)
		])));
	}

	function renderRules() {
		tableTitle.textContent = rules.length+' 条 · 优先级从上到下';
		store.disabled = !changed || editing >= 0;
		dom.content(list,rules.length?rules.map((rule,index)=>{
			const position=index+1;
			const hits = current.matches['route-'+position] || 0;
			const limited = (current.matches['upload-'+position]||0)+(current.matches['download-'+position]||0);
			const flow = [rule.upload ? '↑ '+rule.upload+' kbps' : '',rule.download ? '↓ '+rule.download+' kbps' : ''].filter(Boolean).join(' / ');
			const time = rule.start ? rule.start+'–'+rule.end : '全天';
			const access = {none:'',allow:'允许访问',deny:'禁止访问'}[rule.access || 'none'];
			const dayLabel = rule.days.length===7?'每天':rule.days.map(day=>days[day]).join(' ');
			let state = !rule.enabled ? '已停用' : changed ? '待应用' : current.active[index] ? '当前生效' : '未到时段';
			if (rule.enabled && !changed && current.active[index] && rule.route === 'direct' && !current.settings.direct)
				state = rule.upload || rule.download ? '仅流控生效' : '直连不可用';
			return E('tr',{},[
				E('td',{},[E('strong',{},position+' · '+rule.name),E('small',{},state+' · '+dayLabel+' '+time)]),
				E('td',{},[E('span',{},rule.group ? '分组 · '+rule.group : rule.mac?(labels[rule.mac] || rule.mac):'全部终端'),E('small',{},[current.apps?.[rule.app],rule.target||'任意网段',rule.protocol.toUpperCase(),rule.ports].filter(Boolean).join(' · '))]),
				E('td',{},[E('span',{},routeLabels[rule.route]),E('small',{},[access,flow ? (rule.mode==='independent'?'每台 ':'共享 ')+flow : '无限速'].filter(Boolean).join(' · '))]),
				E('td',{},[E('span',{},changed?'—':String(hits)),E('small',{},changed?'待应用':'超速丢包 '+limited+' · 接入命中 '+(current.matches['access-'+position]||0))]),
				E('td',{},E('div',{'class':'ft-actions'},[
					button('编辑',()=>edit(index)),
					button('上移',()=>move(index,-1)),
					button('下移',()=>move(index,1)),
					button('删除',()=>{
						if(!window.confirm('从草稿中删除「'+rule.name+'」？'))return;
						rules.splice(index,1);
						cancel();
						touch();
					})
				]))
			]);
		}):E('tr',{},E('td',{colspan:5,'class':'fc-empty'},'暂无规则')));
	}

	function touch() {
		changed=true;
		notice.textContent='有未应用的更改';
		renderRules();
	}

	function cancel() {
		editing=-1;
		formPlace.hidden=true;
		dom.content(formPlace,[]);
		renderRules();
	}

	function move(index, direction) {
		if (editing>=0 || !rules[index+direction])
			return;
		[rules[index],rules[index+direction]]=[rules[index+direction],rules[index]];
		touch();
	}

	function edit(index) {
		editing=index;
		const rule=rules[index] || {enabled:true,days:[0,1,2,3,4,5,6],mac:'',route:'none',protocol:'any'};
		const label=input({value:rule.name||'',maxlength:60,required:''});
		const sources=[['','全部终端'],...Object.entries(labels).map(([mac,name])=>[mac,name+' · '+mac])];
		const groups=Object.keys(current.groups||{});
		if(rule.group&&!groups.includes(rule.group))groups.push(rule.group);
		for(const group of groups)sources.push(['group:'+group,'分组 · '+group]);
		if(rule.mac && !labels[rule.mac])
			sources.push([rule.mac,rule.mac]);
		const source=select(sources,rule.group?'group:'+rule.group:rule.mac);
		const mode=select([['shared','共享一个限额'],['independent','每台设备独立限额']],rule.mode||'shared');
		const access=select([['none','不设置'],['allow','允许访问'],['deny','禁止访问']],rule.access||'none');
		const target=input({value:rule.target||'',placeholder:'例如 203.0.113.0/24'});
		const protocol=select([['any','全部'],['tcp','TCP'],['udp','UDP']],rule.protocol);
		const ports=input({value:rule.ports||'',placeholder:'例如 443 或 8000-8080'});
		const route=select(Object.entries(routeLabels),rule.route);
		const application=select([['','任意应用'],...Object.entries(current.apps||{})],rule.app||'');
		route.querySelector('[value=direct]').disabled=!current.settings.direct && rule.route!=='direct';
		const starts=input({type:'time',value:rule.start||''});
		const ends=input({type:'time',value:rule.end||''});
		const upload=input({type:'number',min:0,max:1000000,value:rule.upload||'',placeholder:'不限速'});
		const download=input({type:'number',min:0,max:1000000,value:rule.download||'',placeholder:'不限速'});
		const weekdays=days.map((day,i)=>{
			const check=input({type:'checkbox',value:i});
			check.checked=rule.days.includes(i);
			return check;
		});
		const enabled=input({type:'checkbox'});
		enabled.checked=rule.enabled;
		const error=E('p',{'class':'fc-muted',role:'status'});
		const form=E('form',{'class':'fc-editor'},[
			E('h3',{},index===rules.length?'新增规则':'编辑规则'),
			E('div',{'class':'ft-fields'},[
				field('规则名称',label),field('源设备',source),field('目标 IP / 网段',target),
				field('应用或分类',application),field('协议',protocol),field('目标端口',ports),field('出口路径',route),
				field('接入动作',access),field('限速方式',mode),
				field('上传上限（kbps）',upload),field('下载上限（kbps）',download),
				field('开始时间（北京时间）',starts),field('结束时间（北京时间）',ends)
			]),
			E('fieldset',{'class':'ft-days'},[E('legend',{},'生效星期'),...weekdays.map((box,i)=>E('label',{'class':'fc-check'},[box,days[i]]))]),
			E('label',{'class':'fc-check'},[enabled,'启用规则']),
			E('p',{'class':'fc-muted'},'时间留空表示全天。目标端口须选择 TCP 或 UDP。应用匹配使用近期可识别的 DNS 记录。'),
			error,
			E('div',{'class':'fc-actions'},[
				E('button',{type:'submit','class':'fc-button fc-primary'},'保存到草稿'),button('取消编辑',cancel)
			])
		]);
		form.addEventListener('submit',event=>{
			event.preventDefault();
			const selectedDays=weekdays.filter(box=>box.checked).map(box=>Number(box.value));
			if(!selectedDays.length || (ports.value && protocol.value==='any') || (!!starts.value!==!!ends.value)) {
				error.textContent='检查生效星期、端口协议和时段。';
				return;
			}
			const group=source.value.startsWith('group:')?source.value.slice(6):'';
			rules[index]={name:label.value,mac:group?'':source.value,group,mode:mode.value,access:access.value,app:application.value,target:target.value,protocol:protocol.value,
				ports:ports.value,route:route.value,upload:Number(upload.value),download:Number(download.value),
				start:starts.value,end:ends.value,days:selectedDays,enabled:enabled.checked};
			cancel();
			touch();
		});
		dom.content(formPlace,form);
		formPlace.hidden=false;
		renderRules();
		label.focus({preventScroll:true});
		formPlace.scrollIntoView({block:'nearest'});
	}

	async function submit() {
		store.disabled=true;
		notice.textContent='正在校验并应用…';
		try {
			unwrap(await save(JSON.stringify(rules)));
			current=unwrap(await status());
			rules=current.rules.slice();
			changed=false;
			notice.textContent='规则已应用';
			renderOutlets();
		} catch(error) {
			notice.textContent='应用失败 · '+error.message;
		}
		renderRules();
	}

	const root=E('main',{'class':'fc-root ft-root'},[
		E('link',{rel:'stylesheet',href:L.resource('view/f50-center.css')}),
		E('header',{'class':'fc-heading'},[
			E('div',{},[E('h2',{},'应用与策略'),E('p',{'class':'fc-muted'},'为应用和设备配置线路、带宽及接入规则')])
		]),
		outlet,
		E('section',{'class':'fc-panel'},[
			E('header',{'class':'fc-section-head'},[
				E('div',{},[E('h3',{},'策略规则'),tableTitle]),
				E('div',{'class':'ft-actions'},[
					button('刷新命中',async()=>{
						try{
							current=unwrap(await status());
							if(!changed && editing<0)rules=current.rules.slice();
							renderOutlets();renderRules();
						}catch(error){notice.textContent=error.message;}
					}),
					button('新增规则',()=>edit(rules.length)),store
				])
			]),
			notice,
			E('table',{'class':'fc-table'},[
				E('thead',{},E('tr',{},['规则 · 时段','匹配范围','出口 · 限速','分流命中','操作'].map(label=>E('th',{scope:'col'},label)))),
				list
			])
		]),
		formPlace
	]);
	renderOutlets();
	renderRules();
	return root;
}

return view.extend({
	load(){return Promise.all([status(),devices('')]);},
	render([data,inventory]){
		try{return display(unwrap(data),unwrap(inventory));}
		catch(error){return E('p',{},'无法打开流控分流 · '+error.message);}
	},
	handleSave:null,handleSaveApply:null,handleReset:null
});

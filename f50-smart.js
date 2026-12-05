'use strict';
'require view';
'require rpc';
'require dom';

const read=rpc.declare({object:'f50.center',method:'smart'});
const store=rpc.declare({object:'f50.center',method:'save_smart',params:['data']});
const overview=rpc.declare({object:'f50.center',method:'overview',params:['date']});
const rates=['upload_min','upload_max','download_min','download_max'];
const rateNames=['上行保底','上行最高','下行保底','下行最高'];

function button(label, fn) {
	const node=E('button',{type:'button','class':'fc-button'},label);
	node.addEventListener('click',fn);
	return node;
}

function field(label, control) {
	control.setAttribute('aria-label',label);
	return E('label',{'class':'fc-field'},[E('span',{},label),control]);
}

function dropDown(options, selected) {
	const select=E('select',{},options.map(([value,label])=>E('option',{value},label)));
	select.value=selected;
	return select;
}

function rate(value, placeholder) {
	return E('input',{type:'number',min:0,max:1000000,step:1,value:value||'',placeholder});
}

function checked(response) {
	if (!response || response.error)
		throw new Error(response?.error || '服务未响应');
	return response;
}

function panel(data, inventory) {
	const enabled=E('input',{type:'checkbox'});
	enabled.checked=data.queue.enabled;
	const upload=rate(data.queue.upload,'例如 20000');
	const download=rate(data.queue.download,'例如 100000');
	const messages=E('p',{'class':'fc-muted',role:'status'});
	const grid=E('div',{'class':'fs-classes'});
	const stats=E('div',{'class':'fs-stats'});
	const sources=[['','全部设备'],
		...Object.keys(data.groups).map(group=>['group:'+group,'分组 · '+group]),
		...inventory.devices.map(device=>[device.mac,device.alias||device.name||device.ipv4||device.mac])];
	let classEditors=[];

	function readClasses() {
		return classEditors.map(item=>{
			const values={};
			for(const [key,control] of Object.entries(item.rates))
				values[key]=Number(control.value);
			const target=item.source.value;
			const group=target.startsWith('group:')?target.slice(6):'';
			return {label:item.label.value,mac:group?'':target,group,priority:Number(item.priority.value),
				protocol:item.protocol.value,target:item.target.value,ports:item.ports.value,...values};
		});
	}

	function renderClasses(rows) {
		classEditors=[];
		dom.content(grid,rows.map((row,index)=>{
			const target=row.group?'group:'+row.group:row.mac||'';
			const choices=sources.some(([value])=>value===target)?sources:[...sources,[target,row.group||row.mac]];
			const fields={
				label:E('input',{value:row.label||'',maxlength:48,required:''}),
				source:dropDown(choices,target),
				protocol:dropDown([['any','全部'],['tcp','TCP'],['udp','UDP']],row.protocol||'any'),
				target:E('input',{value:row.target||'',placeholder:'可留空'}),
				ports:E('input',{value:row.ports||'',placeholder:'例如 443 或 8000-8080'}),
				priority:dropDown([['0','高 · 优先借用'],['3','中 · 默认'],['7','低 · 后台']],String(row.priority??3)),
				rates:Object.fromEntries(rates.map(key=>[key,rate(row[key],key.endsWith('_min')?'自动最小值':'与总量一致')]))
			};
				classEditors.push(fields);
			return E('section',{'class':'fs-class'},[
				E('header',{'class':'ft-actions'},[
					E('strong',{},'带宽类 '+(index+1)),
					button('移除',()=>renderClasses(readClasses().filter((_,pos)=>pos!==index)))
				]),
				E('div',{'class':'ft-fields'},[
					field('类别名称',fields.label),field('设备或分组',fields.source),field('优先级',fields.priority),
					field('目标 IP / 网段',fields.target),field('协议',fields.protocol),field('目标端口',fields.ports),
					...rates.map((key,idx)=>field(rateNames[idx]+'（kbps）',fields.rates[key]))
				])
			]);
		}));
	}

	function renderStats(current) {
		const queues=Object.entries(current.stats);
		const labels={ '7f40:1':'总队列', '7f40:ffe':'默认类' };
		current.queue.classes.forEach((row,index)=>{ labels['7f40:'+(16+index).toString(16)]=row.label; });
		dom.content(stats,queues.length?queues.map(([device,rows])=>E('section',{},[
			E('h4',{},(device==='ifbtcq0'?'上行队列': '下行队列')+' · '+device),
			E('div',{'class':'fc-connections'},E('table',{},[
				E('thead',{},E('tr',{},['队列','发送字节','包数','丢包','积压字节','借用次数'].map(title=>E('th',{scope:'col'},title)))),
				E('tbody',{},rows.map(row=>E('tr',{},[labels[row.class]||row.class,row.bytes,row.packets,row.drops,row.backlog,row.borrowed].map(value=>E('td',{},String(value))))))
			]))
		])):E('p',{'class':'fc-muted'},'当前没有运行中的队列。'));
	}

	const save=E('button',{type:'submit','class':'fc-button fc-primary'},'应用智能流控');
	const form=E('form',{'class':'fc-panel fc-editor'},[
		E('h3',{},'带宽调度'),
		E('label',{'class':'fc-check'},[enabled,'启用队列调度']),
		E('div',{'class':'ft-fields'},[
			field('上行总带宽（kbps）',upload),field('下行总带宽（kbps）',download)
		]),
		E('p',{'class':'fc-muted'},'带宽类可保证最低速率并设置最高速率。空闲带宽由优先级较高的类先借用。'),
		grid,
		E('p',{'class':'fc-muted'},'同一设备命中多个带宽类时使用靠前的一条。多个无线接口共用上行队列，下行按接口分别调度。'),
		E('div',{'class':'fc-actions'},[
			button('新增带宽类',()=>renderClasses([...readClasses(),{}])),save
		]),
		messages
	]);
	form.addEventListener('submit',async event=>{
		event.preventDefault();
		save.disabled=true;
		messages.textContent='正在验证并应用队列…';
		try{
			checked(await store(JSON.stringify({
				enabled:enabled.checked,upload:Number(upload.value),download:Number(download.value),classes:readClasses()
			})));
			messages.textContent='设置已应用';
			renderStats(checked(await read()));
		}catch(error){
			messages.textContent='应用失败 · '+error.message;
		}finally{
			save.disabled=false;
		}
	});
	if(!data.available){
		enabled.disabled=true;
		messages.textContent='此设备尚未安装 tc 队列工具。';
	}
	renderClasses(data.queue.classes);
	renderStats(data);
	return E('main',{'class':'fc-root fs-root'},[
		E('link',{rel:'stylesheet',href:L.resource('view/f50-center.css')}),
		E('header',{'class':'fc-heading'},[
			E('div',{},[E('h2',{},'智能流控'),E('p',{'class':'fc-muted'},'受管接口 · '+(data.interfaces.join(' / ')||'—'))])
		]),
		form,
		E('section',{'class':'fc-panel fs-monitor'},[
			E('header',{'class':'fc-section-head'},[
				E('h3',{},'队列状态'),
				button('刷新状态',async()=>{
					try{renderStats(checked(await read()));}
					catch(error){dom.content(stats,E('p',{},error.message));}
				})
			]),
			stats
		])
	]);
}

return view.extend({
	load(){ return Promise.all([read(),overview('')]); },
	render([data,inventory]){
		try { return panel(checked(data),checked(inventory)); }
		catch(error){ return E('p',{},'无法打开智能流控 · '+error.message); }
	},
	handleSave:null,handleSaveApply:null,handleReset:null
});

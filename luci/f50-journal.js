'use strict';
'require view';
'require rpc';
'require dom';

const fetchLog=rpc.declare({object:'f50.center',method:'journal',params:['kind','query','mac']});
const fetchInventory=rpc.declare({object:'f50.center',method:'overview',params:['date']});
const types=[['terminal','局域网事件'],['dns','DNS 与应用'],['im','IM 活动']];
const statuses={online:'终端上线',offline:'终端离线',pause:'暂停网络',resume:'恢复网络',group:'分组调整',policy:'修改终端设置',limit:'设备限速'};
const format=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});
const requested=new URLSearchParams(window.location.search).get('mac')||'';
const selectedMac=/^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(requested)?requested:'';

function time(value){return value?format.format(Number(value)*1000):'—';}

function panel(initial,inventory){
	let kind='terminal';
	let serial=0;
	const rows=E('tbody');
	const header=E('tr');
	const notice=E('p',{'role':'status','class':'fc-muted'});
	const scope=E('p',{'class':'fc-muted'});
	const query=E('input',{type:'search',placeholder:'搜索设备、域名、地址或应用代号','aria-label':'搜索日志'});
	const deviceOptions=inventory.devices.map(row=>[row.mac,row.alias||row.name||row.ipv4||row.mac]);
	if(selectedMac&&!deviceOptions.some(([mac])=>mac===selectedMac))
		deviceOptions.push([selectedMac,selectedMac]);
	const device=E('select',{'aria-label':'筛选设备'},[
		E('option',{value:''},'全部终端'),
		...deviceOptions.map(([key,name])=>E('option',{value:key},name))
	]);
	device.value=selectedMac;
	const logType=E('select',{'aria-label':'日志类型'},types.map(([value,label])=>
		E('option',{value},label)));
	logType.addEventListener('change',()=>{
		kind=logType.value;
		refresh();
	});
	const titles={
		terminal:['时间','设备','事件','详情'],
		dns:['时间','设备','域名','应用','解析 IP'],
		im:['首次活动','设备','应用','状态','最近检测','活动超时']
	};

	function draw(result){
		if(result.error)throw new Error(result.error);
		dom.content(header,titles[kind].map(label=>E('th',{scope:'col'},label)));
		scope.textContent=kind==='terminal'?'记录设备上下线和管控操作，保留 90 天。':
			kind==='dns'?'记录可见的普通 DNS 响应，保留 7 天。':'活动来自可关联的连接，保留 7 天。';
		const status=result.truncated?' · 仅显示最近 250 条':'';
		notice.textContent=(kind!=='terminal'&&!result.observer?'DNS 观察服务未启用 · ':'')+result.records.length+' 条'+status;
		dom.content(rows,result.records.length?result.records.map(record=>{
			const endpoint=[E('strong',{},record.device),record.device!==record.mac?E('small',{},record.mac):null];
			const app=result.apps[record.app]||record.app||'未分类';
			const cells=kind==='terminal'?[time(record.stamp),endpoint,statuses[record.action]||record.action,record.detail||'—']:
				kind==='dns'?[time(record.stamp),endpoint,record.domain,app,record.address||'—']:
				[time(record.started),endpoint,app,record.ended?'已超时':'检测到活动',time(record.seen),time(record.ended)];
			return E('tr',{},cells.map((value,index)=>E('td',{'data-label':titles[kind][index]},value)));
		}):E('tr',{},E('td',{colspan:titles[kind].length,'class':'fc-empty'},'没有匹配的日志')));
	}

	async function refresh(){
		const token=++serial;
		notice.textContent='正在读取日志…';
		try{
			const result=await fetchLog(kind,query.value.trim(),device.value);
			if(token===serial)draw(result);
		}catch(error){
			if(token===serial)notice.textContent='日志读取失败 · '+error.message;
		}
	}
	const search=E('button',{type:'submit','class':'fc-button fc-primary'},'查询');
	const form=E('form',{'class':'fc-filter'},[query,device,search]);
	form.addEventListener('submit',event=>{event.preventDefault();refresh();});
	device.addEventListener('change',refresh);
	draw(initial);
	return E('main',{'class':'fc-root fl-root'},[
		E('link',{rel:'stylesheet',href:L.resource('view/f50-center.css')}),
		E('header',{'class':'fc-heading'},[E('h2',{},'日志中心'),scope]),
		E('section',{'class':'fc-panel'},[
			E('header',{'class':'fc-section-head'},[logType,notice]),
			form,
			E('table',{'class':'fc-table'},[E('thead',{},header),rows])
		])
	]);
}

return view.extend({
	load(){return Promise.all([fetchLog('terminal','',selectedMac),fetchInventory('')]);},
	render([initial,inventory]){
		try{return panel(initial,inventory);}
		catch(error){return E('p',{},'无法打开日志中心 · '+error.message);}
	},
	handleSave:null,handleSaveApply:null,handleReset:null
});

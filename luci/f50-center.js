'use strict';
'require view';
'require rpc';
'require dom';
'require ui';

const overview = rpc.declare({object: 'f50.center', method: 'overview', params: ['date']});
const detail = rpc.declare({object: 'f50.center', method: 'detail', params: ['mac', 'date']});
const usageRange = rpc.declare({object:'f50.center', method:'usage_range', params:['mac','start','end']});
const batch = rpc.declare({object:'f50.center', method:'batch', params:['action','members','category','upload','download']});
const setLimits = rpc.declare({object:'f50.center', method:'set_limits', params:['mac','upload','download']});
const configure = rpc.declare({
	object: 'f50.center', method: 'configure',
	params: ['mac', 'alias', 'category', 'note', 'upload', 'download', 'paused']
});

const timeFormat = new Intl.DateTimeFormat('zh-CN', {
	timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
	hour: '2-digit', minute: '2-digit', second: '2-digit'
});
const numberFormat = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 1});
const up = row => (row.up4 || 0) + (row.up6 || 0);
const down = row => (row.down4 || 0) + (row.down6 || 0);
const name = row => row.alias || row.name || '未命名设备';
const bytes = value => units(value, 1024, ['B', 'KB', 'MB', 'GB', 'TB']);
const speed = value => units(value, 1000, ['bps', 'kbps', 'Mbps', 'Gbps']);
const stamp = seconds => seconds ? timeFormat.format(seconds * 1000) : '—';

function units(value, base, names) {
	const index = value > 0 ? Math.min(names.length - 1, Math.floor(Math.log(value) / Math.log(base))) : 0;
	return numberFormat.format(value / Math.pow(base, index)) + ' ' + names[index];
}

function ensure(result) {
	if (!result || result.error)
		throw new Error(result?.error || '服务未返回数据');
	return result;
}

function option(value, title) {
	return E('option', {value}, title);
}

function title(level, value) {
	return E(level, {}, value);
}

function button(value, callback, primary) {
	const node = E('button', {type: 'button', 'class': primary ? 'fc-button fc-primary' : 'fc-button'}, value);
	node.addEventListener('click', callback);
	return node;
}

function badge(text, tone) {
	return E('span', {'class': 'fc-badge ' + (tone || '')}, text);
}

function downloadCsv(filename, head, rows) {
	const safe = value => {
		let s = String(value ?? '');
		if (/^[\s\uFEFF]*[=+@-]|^[\t\r\n]/.test(s))
			s = "'" + s;
		return '"' + s.replace(/"/g, '""') + '"';
	};
	const data = [head, ...rows].map(row => row.map(safe).join(',')).join('\r\n');
	const url = URL.createObjectURL(new Blob(['\uFEFF' + data], {type: 'text/csv;charset=utf-8'}));
	const link = E('a', {href: url, download: filename});
	document.body.appendChild(link);
	link.click();
	link.remove();
	window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function csv(rows, date) {
	downloadCsv('F50-终端用量-' + date + '.csv',
		['北京时间日期', '设备', '分组', '类型', 'IPv4', 'IPv6', 'MAC', 'IPv4上传字节', 'IPv4下载字节', 'IPv6上传字节', 'IPv6下载字节'],
		rows.map(row => [date, name(row), row.category, row.kind, row.ipv4,
			row.ipv6, row.mac, row.up4, row.down4, row.up6, row.down6]));
}

function hourlyChart(points) {
	const hours = Object.fromEntries(points.map(record => [record.hour, record]));
	const peak = Math.max(1, ...points.map(record => down(record) + up(record)));
	return E('div', {'class': 'fc-chart'}, [
		E('div', {'class': 'fc-legend'}, [
			E('span', {'class': 'fc-blue'}, '● 下载'), E('span', {'class': 'fc-green'}, '● 上传')
		]),
		E('div', {'class': 'fc-bars'}, Array.from({length: 24}, (_, hour) => {
			const content = hours[hour] || {};
			const label = String(hour).padStart(2, '0') + ':00';
			return E('div', {'class': 'fc-bar-slot', title: label + ' 下载 ' + bytes(down(content)) + ' / 上传 ' + bytes(up(content))}, [
				E('span', {'class': 'fc-bar-download', style: 'height:' + (100 * down(content) / peak) + '%'}),
				E('span', {'class': 'fc-bar-upload', style: 'height:' + (100 * up(content) / peak) + '%'})
			]);
		})),
		E('div', {'class': 'fc-axis'}, ['00:00', '06:00', '12:00', '18:00', '23:00'].map(x => E('span', {}, x))),
		E('details', {}, [
			E('summary', {}, '每小时明细'),
			E('ul', {'class': 'fc-hours'}, points.length ? points.map(row => E('li', {},
				String(row.hour).padStart(2, '0') + ':00 · 下载 ' + bytes(down(row)) + ' · 上传 ' + bytes(up(row))))
				: [E('li', {}, '该日期暂无记录')])
		])
	]);
}

function detailFacts(device, live, identity) {
	const radio = live.wifi?.[device.mac] || {};
	const values = [
		['MAC', device.mac],
		['识别名称', device.name || '待识别'],
		['名称依据', device.name ? identity.name_source || '历史记录，来源未保存' : '待识别'],
		['类型依据', device.kind_source || (device.kind ? identity.kind_source || '历史记录，来源未保存' : '待识别')],
		['MAC 厂商', device.vendor || (device.private_mac ? '本地管理地址，无法按前缀识别' : '暂无厂商记录')],
		[device.online ? 'IPv4' : '上次 IPv4', device.ipv4 || '—'],
		[device.online ? 'IPv6' : '上次 IPv6', device.ipv6 || '—'],
		['接入接口', device.online ? radio.interface || (live.lan_clients?.includes(device.mac) ? 'LAN 邻居（端口未知）' : '—') : '—'],
		['无线网络', device.online ? radio.ssid || '—' : '—'],
		['无线频率', device.online && radio.frequency ? radio.frequency + ' MHz' : '—'],
		['信号', live.signal?.[device.mac] ? live.signal[device.mac] + ' dBm' : '—'],
		['首次发现', stamp(device.first_seen)],
		['最后活动', stamp(device.last_seen)]
	];
	return E('dl', {'class': 'fc-facts'}, values.map(([label, value]) => E('div', {}, [E('dt', {}, label), E('dd', {}, value)])));
}

function devicePolicy(device, live, counts) {
	const configured = !!(device.paused || device.upload || device.download);
	const rates = device.online && live.counters_ready ? live.rates?.[device.mac] || [0, 0] : null;
	const directions = [['上传', 'upload', 0], ['下载', 'download', 1]];
	const items = directions.map(([label, direction, index]) => {
		const rate = device[direction];
		const key = (device.paused ? 'pause' : 'limit') + '/' + direction;
		const configuredText = device.paused ? '已配置暂停' + (rate ? ' · 保留上限 ' + speed(rate * 1000) : '') :
			rate ? '固定上限 ' + speed(rate * 1000) : '未设固定上限';
		const counter = counts?.[key];
		const applied = counter == null ?
			(device.paused || rate ? ' · 未确认规则已挂载' : '') :
			' · 已挂载 · 丢弃 ' + numberFormat.format(counter) + ' 包';
		return E('li', {}, [
			E('strong', {}, label),
			E('span', {}, configuredText + applied),
			E('span', {'class':'fc-muted'}, rates ? '采样速率 ' + speed(rates[index]) : '暂无实时采样')
		]);
	});
	return E('section', {'class':'fc-connection-section'}, [
		title('h4', '设备固定管控'),
		E('ul', {'class':'fc-logs'}, items),
		E('p', {'class':'fc-muted'}, configured ?
			'丢包计数来自当前内核规则，规则重建后重新累计。其他策略可能同时生效。' :
			'设备未配置固定管控，仍可能受分组、应用规则或智能流控约束。'),
		E('a', {href:L.url('admin/terminals/traffic')}, '查看应用策略与全局规则计数')
	]);
}

function dnsEvidence(entries) {
	return E('details', {'class':'fc-connection-section'}, [
		E('summary', {}, '最近 DNS 观测'),
		E('p', {'class':'fc-muted'}, '这些记录用于核对域名与地址的关联。实际规则计数见应用与策略页。'),
		E('ol', {'class':'fc-logs'}, entries.length ? entries.map(entry => E('li', {}, [
			E('time', {}, stamp(entry.stamp)),
			E('strong', {}, entry.domain),
			E('span', {}, entry.address || '—'),
			E('span', {'class':'fc-muted'}, entry.app || '未分类')
		])) : [E('li', {}, '暂无 DNS 观测记录')])
	]);
}

function dayTotals(rows, selected, onDate) {
	const peak = Math.max(1, ...rows.map(row => row.upload + row.download));
	return E('div', {'class':'fc-days-list'}, rows.map(row => {
		const choose = button(row.date.slice(5), () => onDate(row.date), row.date === selected);
		choose.setAttribute('aria-label', '查看 '+row.date+' 用量');
		choose.setAttribute('aria-pressed',String(row.date === selected));
		choose.disabled=!row.recorded && row.date!==selected;
		const portion = 100*(row.upload+row.download)/peak;
		return E('div',{'class':'fc-day'},[
			choose,
			E('div',{'class':'fc-day-track','aria-hidden':'true'},E('span',{style:'width:'+portion+'%'})),
			E('small',{'class':'fc-muted'},row.recorded ? bytes(row.upload+row.download) : '无记录')
		]);
	}));
}

function ledger(device, initial, selected, onDate) {
	let rows = initial;
	const start = E('input', {type:'date', required:'', value:initial[0]?.date || selected});
	const end = E('input', {type:'date', required:'', value:selected});
	const totals = E('p', {'class':'fc-muted', role:'status'});
	const results = E('div');
	const submit = E('button', {type:'submit', 'class':'fc-button fc-primary'}, '查询');
	const exportButton = button('导出 CSV', () => downloadCsv(
		'流枢-' + device.mac.replace(/:/g, '-') + '-' + rows[0].date + '-' + rows.at(-1).date + '.csv',
		['北京时间日期', '设备', 'MAC', '上传字节', '下载字节', '在线采样时段数'],
		rows.map(row => [row.date, name(device), device.mac, row.recorded ? row.upload : '',
			row.recorded ? row.download : '', row.observed_slots || ''])));
	const form = E('form', {'class':'fc-actions'}, [formField('开始日期', start), formField('结束日期', end), submit, exportButton]);

	function render() {
		const upSum = rows.reduce((sum,row) => sum + row.upload, 0);
		const downSum = rows.reduce((sum,row) => sum + row.download, 0);
		totals.textContent = '上传 ' + bytes(upSum) + ' · 下载 ' + bytes(downSum) +
			' · ' + rows.filter(row => row.recorded).length + '/' + rows.length + ' 天有记录';
		exportButton.disabled = !rows.length;
		dom.content(results, E('div', {'class':'fc-connections'}, E('table', {'class':'fc-table'}, [
			E('thead', {}, E('tr', {}, ['日期','上传','下载','在线采样'].map(label => E('th', {scope:'col'}, label)))),
			E('tbody', {}, rows.map(row => E('tr', {}, [
				E('td', {}, button(row.date, () => onDate(row.date), row.date === selected)),
				E('td', {'data-label':'上传'}, row.recorded ? bytes(row.upload) : '无记录'),
				E('td', {'data-label':'下载'}, row.recorded ? bytes(row.download) : '无记录'),
				E('td', {'data-label':'在线采样'}, row.observed_slots ? row.observed_slots + ' 个五分钟时段' : '—')
			])))
		])));
	}
	form.addEventListener('submit', async event => {
		event.preventDefault();
		submit.disabled = true;
		exportButton.disabled = true;
		totals.textContent = '正在读取账单…';
		try {
			rows = ensure(await usageRange(device.mac, start.value, end.value)).days;
			render();
		} catch (error) {
			totals.textContent = '查询失败 · ' + error.message;
			exportButton.disabled = !rows.length;
		} finally {
			submit.disabled = false;
		}
	});
	render();
	return E('details', {'class':'fc-connection-section'}, [
		E('summary', {}, '自定义日期与导出'),
		form, totals, results,
		E('p', {'class':'fc-muted'}, '最多查询 90 天。在线采样以五分钟时段计数，历史记录可能只包含已统计到的流量。')
	]);
}

function connectionTable(connections) {
	if (!connections)
		return E('p', {'class': 'fc-muted'}, '设备离线。');
	if (!connections.available)
		return E('p', {'class': 'fc-muted'}, '暂时无法读取连接。');
	if (!connections.entries.length)
		return E('p', {'class': 'fc-muted'}, '当前没有连接。');
	const headings = ['协议', '本地端口', '目标地址', '目标端口', '连接状态'];
	const body=E('tbody');
	const note=E('span',{'class':'fc-muted','aria-live':'polite'});
	const filter=E('select',{'aria-label':'连接协议'},[
		option('','全部协议'),...Array.from(new Set(connections.entries.map(row=>row.protocol))).sort().map(protocol=>option(protocol,protocol))
	]);
	const lookup=E('input',{type:'search',placeholder:'搜索目标 IP 或端口','aria-label':'搜索连接'});
	function render(){
		const query=lookup.value.trim().toLowerCase();
		const rows=connections.entries.filter(row=>(!filter.value||row.protocol===filter.value)&&
			[row.target,row.source_port,row.target_port,row.state].join(' ').toLowerCase().includes(query));
		note.textContent='显示 '+rows.length+' / '+connections.entries.length+' 条'+
			(connections.truncated?' · 达到本次显示上限':'');
		dom.content(body,rows.length?rows.map(row=>E('tr',{},
			[row.protocol,row.source_port,row.target,row.target_port,row.state].map(value=>E('td',{},String(value||'—'))))):
			E('tr',{},E('td',{colspan:5},'没有匹配的连接')));
	}
	filter.addEventListener('change',render);
	lookup.addEventListener('input',render);
	render();
	return E('div',{},[
		E('div',{'class':'fc-tools fc-connection-tools'},[lookup,filter,note]),
		E('div',{'class':'fc-connections'},E('table',{},[
			E('thead',{},E('tr',{},headings.map(value=>E('th',{scope:'col'},value)))),body
		]))
	]);
}

function formField(label, field) {
	return E('label', {'class': 'fc-field'}, [E('span', {}, label), field]);
}

function limitDialog(device, afterSave, batchOptions) {
	const bulkMode = !!batchOptions;
	const rate = value => E('input', {type:'number', min:0, max:1000000, step:1, value:value || '', placeholder:'不限速'});
	const upload = rate(device.upload);
	const download = rate(device.download);
	const status = E('p', {role:'status', 'class':'fc-muted'});
	const save = E('button', {type:'submit', 'class':'fc-button fc-primary'}, '保存限速');
	const cancel = button('取消', () => ui.hideModal());
	const clear = button('解除限速', () => apply(0, 0));
	clear.hidden = !bulkMode && !device.upload && !device.download;
	const form = E('form', {'class':'fc-root'}, [
		E('p', {}, bulkMode ? '将统一设置所选 '+batchOptions.count+' 台设备的上传和下载上限。' :
			[name(device), ' · ', device.ipv4 || device.ipv6 || device.mac]),
		formField('上传上限（kbps）', upload),
		formField('下载上限（kbps）', download),
		E('p', {'class':'fc-muted'}, '留空或填 0 表示不限速。5000 kbps = 5 Mbps。'),
		status, E('div', {'class':'fc-actions'}, [save, clear, cancel])
	]);
	async function apply(upRate, downRate) {
		save.disabled = clear.disabled = cancel.disabled = true;
		status.textContent = '正在应用…';
		try {
			if (bulkMode)
				await batchOptions.apply(upRate, downRate);
			else
				ensure(await setLimits(device.mac, upRate, downRate));
			ui.hideModal();
			await afterSave(upRate, downRate);
		} catch (error) {
			status.textContent = '保存失败 · ' + error.message;
		} finally {
			save.disabled = clear.disabled = cancel.disabled = false;
		}
	}
	form.addEventListener('submit', event => {
		event.preventDefault();
		apply(Number(upload.value), Number(download.value));
	});
	ui.showModal(bulkMode ? '批量限速' : '设备限速', [form]);
}

function editor(device, afterSave) {
	const alias = E('input', {value: device.alias, maxlength: 80, placeholder: '例如 客厅电视'});
	const category = E('input', {value: device.category, maxlength: 40, placeholder: '例如 家庭、IoT'});
	const note = E('textarea', {maxlength: 300, rows: 2}, device.note);
	const upload = E('input', {type: 'number', value: device.upload || '', min: 0, max: 1000000, step: 1, placeholder: '不限速'});
	const download = E('input', {type: 'number', value: device.download || '', min: 0, max: 1000000, step: 1, placeholder: '不限速'});
	const paused = E('input', {type: 'checkbox'});
	paused.checked = !!device.paused;
	const message = E('span', {role: 'status', 'class': 'fc-muted'});
	const save = E('button', {type: 'submit', 'class': 'fc-button fc-primary'}, '保存设备设置');
	const root = E('form', {'class': 'fc-editor'}, [
		title('h4', '管理设置'),
		E('div', {'class': 'fc-editor-fields'}, [
			formField('设备备注名', alias), formField('分组', category),
			formField('上传上限（kbps）', upload), formField('下载上限（kbps）', download)
		]),
		formField('备注', note),
		E('label', {'class': 'fc-check'}, [paused, '暂停该设备通过 F50 收发 IP 流量']),
		E('div', {'class': 'fc-actions'}, [save, message])
	]);
	root.addEventListener('submit', async event => {
		event.preventDefault();
		if (paused.checked && !device.paused && !window.confirm('暂停 ' + name(device) + ' 的网络访问？'))
			return;
		save.disabled = true;
		message.textContent = '正在保存…';
		try {
			ensure(await configure(device.mac, alias.value, category.value, note.value,
				Number(upload.value), Number(download.value), paused.checked));
			message.textContent = '已保存';
			await afterSave();
		} catch (error) {
			message.textContent = '保存失败 · ' + error.message;
		} finally {
			save.disabled = false;
		}
	});
	return root;
}

function createCenter(initial) {
	let state = initial;
	let visible = [];
	let selected = '';
	let requestId = 0;
	let loading = false;
	let mutating = false;
	const picked = new Set();
	const search = E('input', {type: 'search', placeholder: '搜索名称、分组、IP 或 MAC', 'aria-label': '搜索终端'});
	const listMode = E('select', {'aria-label':'接入列表'}, [
		option('current','当前接入'), option('history','历史接入')
	]);
	const scope = E('select', {'aria-label': '设备状态筛选'}, [
		option('all','全部状态'), option('controlled','已限速或暂停'), option('unknown','未识别')
	]);
	const listTitle = title('h3','当前接入终端');
	const activityHeading = E('th', {scope:'col'}, '实时速率');
	const groupFilter=E('select',{'aria-label':'分组筛选'});
	const order = E('select', {'aria-label': '排序'}, [
		option('usage','总用量优先'), option('live','实时速率优先'), option('recent','最近活动优先')
	]);
	const date = E('input', {type: 'date', value: initial.day || '', 'aria-label': '用量日期'});
	const report = E('p', {'class': 'fc-muted', role: 'status'});
	const diagnostics = button('采集诊断', () => {
		const live = state.live || {};
		ui.showModal('采集诊断', [
			E('div', {'class':'fc-root'}, [
				E('ul', {'class':'fc-logs'}, [
					E('li', {}, '最近采样 · ' + (live.stamp ? stamp(live.stamp) : '暂无近期采样')),
					E('li', {}, '受管接口 · ' + (live.interfaces?.join('、') || '当前采样未提供接口')),
					E('li', {}, 'LAN 邻居 · ' + (live.neighbor_ready ? '已读取邻居表' : '当前采样未确认')),
					E('li', {}, 'Wi-Fi 关联 · ' + (live.association_ready ? '已收到关联数据' : '当前采样未确认')),
					E('li', {}, 'nftables 流量计数 · ' + (live.counters_ready ? '已读取收发计数' : '当前采样未确认'))
				]),
				E('div', {'class':'fc-actions'}, [button('关闭', () => ui.hideModal())])
			])
		]);
	});
	const body = E('tbody');
	const summary = E('div', {'class': 'fc-summary'});
	const count = E('p', {'class': 'fc-muted'});
	const inspector = E('section', {'class': 'fc-panel fc-inspector', id: 'fc-detail', hidden: ''});
	const eventTitles = {online:'上线',offline:'离线',pause:'暂停网络',resume:'恢复网络',policy:'更改设置',group:'调整分组',limit:'设备限速'};
	const selection=E('span',{'class':'fc-muted','aria-live':'polite'});
	const bulkNotice=E('span',{'class':'fc-muted',role:'status'});
	const pickAll=button('选择筛选结果',()=>{
		for(const row of visible){
			if(picked.size>=64) break;
			picked.add(row.mac);
		}
		renderRows();
	});
	const clear=button('取消选择',()=>{picked.clear();renderRows();});
	const assign=button('调整分组',()=>{
		const members=Array.from(picked);
		const category=E('input',{maxlength:40,placeholder:'留空可取消分组'});
		const form=E('form',{'class':'fc-root'},[
			formField('分组名称',category),
			E('div',{'class':'fc-actions'},[
				E('button',{type:'submit','class':'fc-button fc-primary'},'应用分组'),
				button('取消',()=>ui.hideModal())
			])
		]);
		form.addEventListener('submit',event=>{
			event.preventDefault();
			ui.hideModal();
			operate('group',members,category.value);
		});
		ui.showModal('为 '+members.length+' 台设备调整分组',[form]);
	});
	const pause=button('暂停选中',()=>operate('pause',Array.from(picked)));
	const resume=button('恢复选中',()=>operate('resume',Array.from(picked)));
	const limit = button('批量限速', () => {
		const members = Array.from(picked);
		limitDialog({}, () => refresh(false), {
			count: members.length,
			apply: async (upload, download) => {
				const result = ensure(await batch('limit', JSON.stringify(members), '', upload, download));
				bulkNotice.textContent = '已更新 '+result.changed+' 台设备';
			}
		});
	});
	const bulk=E('div',{'class':'fc-bulk'},[E('strong',{},'批量管理'),selection,pickAll,clear,limit,assign,pause,resume]);
	bulkNotice.classList.add('fc-operation-status');

	async function operate(action, members, group=''){
		if(mutating || !members.length)
			return;
		if(action==='pause' && !window.confirm('暂停 '+members.length+' 台设备的网络访问？'))
			return;
		mutating=true;
		bulkNotice.textContent='正在应用…';
		renderRows();
		try{
			const result=ensure(await batch(action,JSON.stringify(members),group,0,0));
			bulkNotice.textContent='已更新 '+result.changed+' 台设备';
			await refresh(false);
			const focused=state.devices.find(row=>row.mac===selected);
			if(focused&&members.includes(focused.mac))
				await open(focused,false);
		}catch(error){
			bulkNotice.textContent='操作失败 · '+error.message;
		}finally{
			mutating=false;
			renderRows();
		}
	}

	function updateGroups(){
		const choices=Array.from(new Set(state.devices.map(row=>row.category).filter(Boolean))).sort();
		const previous=groupFilter.value;
		dom.content(groupFilter,[option('all','所有分组'),option('none','未分组'),...choices.map(name=>option('g:'+name,name))]);
		if(Array.from(groupFilter.options).some(option=>option.value===previous))
			groupFilter.value=previous;
	}

	async function changeDay(newDay){
		date.value=newDay;
		await refresh(true);
		if(selected){
			const row=state.devices.find(row=>row.mac===selected);
			if(row)
				await open(row,false);
			else {
				selected='';inspector.hidden=true;renderRows();
			}
		}
	}

	async function open(row, moveFocus = true) {
		selected = row.mac;
		renderRows();
		const token = ++requestId;
		inspector.hidden = false;
		dom.content(inspector, E('p', {'class': 'fc-muted'}, '正在读取设备详情…'));
		try {
			const result = ensure(await detail(row.mac, state.day));
			if (token !== requestId)
				return;
			const close = button('关闭', () => {
				selected = '';
				++requestId;
				inspector.hidden = true;
				renderRows();
			});
			const heading = E('h3', {tabindex: '-1'}, name(row));
			dom.content(inspector, [
				E('header', {'class': 'fc-section-head'}, [
					E('div', {}, [heading, E('p', {'class': 'fc-muted'}, [row.kind || row.vendor || '类型未知', row.category ? ' · ' + row.category : ''])]),
					E('div',{'class':'fc-tools'},[
						E('a',{href:L.url('admin/terminals/journal')+'?mac='+encodeURIComponent(row.mac)},'设备日志'),
						close
					])
				]),
				detailFacts(row, state.live || {}, result.identity || {}),
				devicePolicy(row, state.live || {}, result.fixed_rules),
				dnsEvidence(result.dns_entries || []),
				E('div', {'class': 'fc-detail-grid'}, [
					E('section', {}, [
						title('h4', state.day + ' · 小时用量'),
						hourlyChart(result.hourly),
						E('p', {'class': 'fc-muted'}, 'IPv4 ↓ ' + bytes(row.down4) + ' / ↑ ' + bytes(row.up4) +
							'　IPv6 ↓ ' + bytes(row.down6) + ' / ↑ ' + bytes(row.up6))
					]),
					E('section', {}, [
						title('h4', '最近活动'),
						E('ol', {'class': 'fc-logs'}, result.events.length ? result.events.map(event =>
							E('li', {}, [
								E('time', {datetime: new Date(event.stamp * 1000).toISOString()}, stamp(event.stamp)),
								E('strong', {}, eventTitles[event.action] || event.action),
								E('span', {'class': 'fc-muted'}, event.detail)
							])) : [E('li', {}, '暂无事件')])
					])
				]),
				E('section',{'class':'fc-connection-section'},[
					title('h4','近七天用量'),
					dayTotals(result.daily||[],state.day,changeDay)
				]),
				ledger(row, result.daily || [], state.day, changeDay),
				E('details', {'class': 'fc-connection-section'}, [
					E('summary', {}, '当前连接'),
					connectionTable(result.connections)
				]),
				editor(row, async () => {
					await refresh(false);
					const latest = state.devices.find(device => device.mac === row.mac);
					if (latest && selected === row.mac)
						await open(latest, false);
				})
			]);
			if (moveFocus) {
				heading.focus({preventScroll: true});
				inspector.scrollIntoView({block: 'nearest'});
			}
		} catch (error) {
			if (token === requestId)
				dom.content(inspector, E('p', {}, '详情读取失败 · ' + error.message));
		}
	}

	function renderRows() {
		const needle = search.value.trim().toLowerCase();
		const rates = state.live?.rates || {};
		const historical = listMode.value === 'history';
		const candidates = state.devices.filter(row => historical ? !row.online : !!row.online);
		const allowed = new Set(candidates.map(row => row.mac));
		for (const mac of picked)
			if (!allowed.has(mac)) picked.delete(mac);
		listTitle.textContent = historical ? '历史接入终端' : '当前接入终端';
		activityHeading.textContent = historical ? '最后活动' : '实时速率';
		visible = candidates.filter(row => {
			const catalog = [name(row), row.kind, row.vendor, row.category, row.note, row.ipv4, row.ipv6, row.mac].join(' ').toLowerCase();
			const group=groupFilter.value;
			if(!catalog.includes(needle)|| (group!=='all'&&(group==='none'?row.category:group!=='g:'+row.category)))
				return false;
			const controlled = row.upload || row.download || row.paused;
			return ({all: true, controlled, unknown: !row.name && !row.kind})[scope.value];
		});
		const score = row => order.value === 'live' ? (rates[row.mac] || [0, 0]).reduce((a,b) => a+b) :
			order.value === 'recent' ? row.last_seen : down(row) + up(row);
		visible.sort((a,b) => score(b)-score(a));
		count.textContent = visible.length + ' / ' + candidates.length + ' 台终端';
		exportBtn.disabled = !visible.length;
		const hiddenCount = picked.size - visible.filter(row => picked.has(row.mac)).length;
		selection.textContent = '已选 '+picked.size+' / 64 台' + (hiddenCount ? '（筛选外 '+hiddenCount+' 台）' : '');
		pickAll.disabled=mutating||!visible.length||picked.size>=64;
		clear.disabled=mutating||!picked.size;
		for(const control of [limit,assign,pause,resume])control.disabled=mutating||!picked.size;
		dom.content(body, visible.length ? visible.map(row => {
			const rate = rates[row.mac] || [0,0];
			const label = E('button', {type: 'button', 'class': 'fc-device-link', 'aria-expanded': String(selected === row.mac)}, name(row));
			label.addEventListener('click', () => open(row));
			const pick=E('input',{type:'checkbox','aria-label':'选择 '+name(row)});
			pick.checked=picked.has(row.mac);
			pick.disabled=mutating||(!pick.checked&&picked.size>=64);
			pick.addEventListener('change',()=>{
				if(pick.checked)picked.add(row.mac);
				else picked.delete(row.mac);
				renderRows();
			});
			const limits = [];
			if (row.paused) limits.push(badge('已暂停','fc-red'));
			if (row.upload || row.download) {
				for (const [label, value] of [['上传', row.upload], ['下载', row.download]]) {
					limits.push(E('span', {'class':'fc-policy-cap'}, [
						E('span', {'class':'fc-muted'}, label),
						E('span', {'class':value ? 'fc-policy-rate' : 'fc-muted'},
							value ? speed(value * 1000) : '不限速')
					]));
				}
			}
			if (!limits.length) limits.push(E('span', {'class':'fc-muted'}, '不限速'));
			const manage = button('管理', () => {
				const action = (label, run) => button(label, () => {
					ui.hideModal();
					run();
				});
				ui.showModal('管理 '+name(row), [
					E('div', {'class':'fc-root'}, [
						E('p', {'class':'fc-muted'}, row.ipv4 || row.ipv6 || row.mac),
						E('div', {'class':'fc-actions'}, [
							action('设备详情', () => open(row)),
							action('设置限速', () => limitDialog(row, (upload, download) => {
								const current = state.devices.find(device => device.mac === row.mac);
								if (current) Object.assign(current, {upload, download});
								renderRows();
							})),
							action(row.paused ? '恢复网络' : '暂停网络',
								() => operate(row.paused ? 'resume' : 'pause', [row.mac])),
							button('关闭', () => ui.hideModal())
						])
					])
				]);
			});
			manage.setAttribute('aria-label', '管理 · '+name(row));
			manage.setAttribute('aria-haspopup','dialog');
			manage.disabled=mutating;
			return E('tr', {'class': selected === row.mac ? 'fc-selected' : ''}, [
				E('td', {'class': 'fc-device'}, [E('div',{'class':'fc-pick'},[pick,label]), E('small', {}, [row.kind || row.vendor || '类型未知', row.category ? ' · ' + row.category : ''])]),
				E('td', {'class': 'fc-address'}, [E('span', {}, (row.online || !(row.ipv4 || row.ipv6) ? '' : '上次 ') + (row.ipv4 || row.ipv6 || '—')), E('small', {}, row.mac)]),
				E('td', {'class': 'fc-status'}, badge(row.online ? '在线' : '离线', row.online ? 'fc-green' : '')),
				historical ? E('td', {'data-label':'最后活动'}, stamp(row.last_seen)) :
					E('td', {'data-label':'下行 / 上行速率'}, state.live?.counters_ready ? [E('span', {'class':'fc-blue'}, '↓ ' + speed(rate[1])), E('small', {'class':'fc-green'}, '↑ ' + speed(rate[0]))] : '未采集'),
				E('td', {'data-label':'当日用量'}, [E('strong', {}, bytes(down(row) + up(row))), E('small', {}, '↓ ' + bytes(down(row)) + ' · ↑ ' + bytes(up(row)))]),
				E('td', {'class':'fc-policy'}, E('div',{'class':'fc-policy-layout'},[
					E('div',{'class':'fc-policy-summary'},limits),
					manage
				]))
			]);
		}) : E('tr', {}, E('td', {colspan: 6, 'class':'fc-empty'}, candidates.length ? '没有符合筛选条件的终端' : historical ? '暂无历史接入终端' : '暂无当前接入终端')));
	}

	function renderStats() {
		const rows = state.devices;
		const cards = [
			['列表中在线', String(rows.filter(row => row.online).length), '台终端'],
			['当日下载', bytes(rows.reduce((amount,row) => amount + down(row), 0)), '合计'],
			['当日上传', bytes(rows.reduce((amount,row) => amount + up(row), 0)), '合计'],
			['受控终端', String(rows.filter(row => row.paused || row.upload || row.download).length), '台限速或暂停']
		];
		dom.content(summary, cards.map(([label,value,hint]) => E('article', {'class':'fc-card'}, [
			E('span', {}, label), E('strong', {}, value), E('small', {}, hint)
		])));
		report.textContent = state.live?.stamp ? '最近采样 ' + stamp(state.live.stamp) + ' · 北京时间' : '正在等待采集服务';
	}

	async function refresh(showPending) {
		if (loading)
			return;
		loading = true;
		refreshBtn.disabled = true;
		date.disabled = true;
		if (showPending)
			report.textContent = '正在读取终端数据…';
		try {
			state = ensure(await overview(date.value || ''));
			date.value = state.day;
			renderStats();
			updateGroups();
			renderRows();
		} catch (error) {
			report.textContent = '数据读取失败 · ' + error.message;
		} finally {
			refreshBtn.disabled = false;
			date.disabled = false;
			loading = false;
		}
	}

	const exportBtn = button('导出 CSV', () => csv(visible, state.day), true);
	const refreshBtn = button('刷新', () => refresh(true));
	search.addEventListener('input', renderRows);
	scope.addEventListener('change', renderRows);
	listMode.addEventListener('change', () => {
		picked.clear();
		selected = '';
		requestId++;
		inspector.hidden = true;
		bulkNotice.textContent = '';
		order.value = listMode.value === 'history' ? 'recent' : 'usage';
		renderRows();
	});
	order.addEventListener('change', renderRows);
	groupFilter.addEventListener('change',renderRows);
	date.addEventListener('change',()=>changeDay(date.value));
	const headings = ['终端', 'IP / MAC', '在线状态', activityHeading, '所选日用量', '管控'];
	const root = E('main', {'class':'fc-root'}, [
		E('link', {rel:'stylesheet', href:L.resource('view/f50-center.css')}),
		E('header', {'class':'fc-heading'}, [
			E('div', {}, [title('h2','终端管理中心'), report]),
			E('div', {'class':'fc-tools'}, [
				date, refreshBtn, exportBtn, diagnostics
			])
		]),
		summary,
		E('section', {'class':'fc-panel'}, [
			E('header', {'class':'fc-section-head'}, [E('div', {}, [listTitle, count]),E('div',{'class':'fc-tools'},[listMode])]),
			E('div', {'class':'fc-filter'}, [search, groupFilter, scope, order]),
			bulk, bulkNotice,
			E('table', {'class':'fc-table'}, [
				E('thead', {}, E('tr', {}, headings.map(label => typeof label === 'string' ? E('th', {scope:'col'}, label) : label))), body
			])
		]),
		inspector
	]);
	renderStats();
	updateGroups();
	renderRows();
	let connected = false;
	const timer = window.setInterval(() => {
		if (root.isConnected) {
			connected = true;
			if (!document.hidden)
				refresh(false);
		} else if (connected) {
			window.clearInterval(timer);
		}
	}, 10000);
	return root;
}

return view.extend({
	load() { return overview(''); },
	render(data) {
		try {
			return createCenter(ensure(data));
		} catch (error) {
			return E('p', {}, '无法打开终端管理中心 · ' + error.message);
		}
	},
	handleSave: null,
	handleSaveApply: null,
	handleReset: null
});

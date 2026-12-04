// Isolated tests of the dashboard's real group-link functions. No browser packages.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('astro_trade/app.py', 'utf8');
const start = source.indexOf('const groupSender = workspaceNewId();');
const end = source.indexOf('async function initWorkspace()', start);
assert(start >= 0 && end > start, 'workspace link code must exist');
const section = source.slice(start, end);
const ids = ['wsLink','wsGroup','ofSource','ofSymbol','ofInterval','ofSummary','ofBook','ofProfile',
  'ofSessions','ofSessionLevels','ofTpo','ofFootprint','ofStudies','ofMarkers','ofTape',
  'ofStatus','wsStatus'];
const elements = Object.fromEntries(ids.map(id => [id, {value:'', checked:false, textContent:'old snapshot'}]));
elements.wsLink.checked = true;
elements.wsGroup.value = 'Crypto';
elements.ofSource.value = 'binance';
elements.ofSymbol.value = 'BTCUSDT';
elements.ofInterval.value = '60';
const context = {elements, $: id => elements[id], workspaceNewId: () => 'this-window',
  localStorage:{setItem(k,v){context.stored = JSON.parse(v)}}, assert, orderflowRequest:0, clearFootprint() {},
  Math, JSON};
vm.runInNewContext(section + `
  receiveGroupSettings({version:1,sender:'peer',group:'Other',venue:'binance',symbol:'ETHUSDT',interval:'300'});
  assert.equal(elements.ofSymbol.value,'BTCUSDT');
  receiveGroupSettings({version:1,sender:'this-window',group:'Crypto',venue:'binance',symbol:'ETHUSDT',interval:'300'});
  assert.equal(elements.ofSymbol.value,'BTCUSDT');
  receiveGroupSettings({version:1,sender:'peer',group:'Crypto',venue:'coinbase',symbol:'ETH-USD',interval:'300'});
  assert.equal(elements.ofSource.value,'coinbase');
  assert.equal(elements.ofSymbol.value,'ETH-USD');
  assert.equal(elements.ofInterval.value,'300');
  assert.equal(elements.ofSessions.textContent,'No data loaded.');
  assert.match(elements.ofStatus.textContent,/Reload/);
  assert.equal(orderflowRequest,1);
  elements.wsLink.checked = false;
  receiveGroupSettings({version:1,sender:'peer',group:'Crypto',venue:'binance',symbol:'SOLUSDT',interval:'60'});
  assert.equal(elements.ofSymbol.value,'ETH-USD');
  elements.wsLink.checked = true;
  publishGroupSettings(true);
  assert.equal(stored.group,'Crypto');
  assert.equal(stored.venue,'coinbase');
  assert.equal(stored.symbol,'ETH-USD');
  assert.equal(stored.interval,'300');
  assert(!Object.hasOwn(stored, 'snapshot'));
`, context);
console.log('Workspace linking logic passed');

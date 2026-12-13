const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(__dirname+'/check.html','utf8');
const field={value:'',focus(){this.onfocus()}}, result={dataset:{}}, reset={}, events={};
const elements={field,result,reset,count:{},focus:{}};
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{
 document:{getElementById:id=>elements[id],activeElement:field},
 window:{addEventListener:(key,handler)=>events[key]=handler}
});
function type(s){for(const letter of s){field.value+=letter;field.oninput()}}
field.focus();type('nura');assert.equal(result.dataset.ok,'yes');
reset.onclick();type('n');events.blur();field.onblur();events.focus();type('ura');
assert.equal(result.dataset.ok,'no');assert.match(elements.count.textContent,/foco: 1$/);
for(const s of ['ura','nnura','nuraaa']){reset.onclick();type(s);assert.equal(result.dataset.ok,'no')}
reset.onclick();type('nura');assert.equal(result.dataset.ok,'yes');
console.log('PASS sequence, blur deduplication, omission, duplicates, extra letters, reset');

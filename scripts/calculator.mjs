import fs from 'node:fs/promises'
import path from 'node:path'
import {createRequire} from 'node:module'
import {pathToFileURL} from 'node:url'
const [wd,rt]=process.argv.slice(2)
const req=createRequire(path.join(rt,'runner.cjs'))
const {Workbook,SpreadsheetFile}=await import(pathToFileURL(req.resolve('@oai/artifact-tool')))
const d=JSON.parse(await fs.readFile(path.join(wd,'data.json'),'utf8'))
const w=Workbook.create(), list=['Заказ','Условия','Замены','Цены','Корзины','Подбор']
const [s,t,a,p,k,h]=list.map(name=>w.worksheets.add(name))
const dark='#17364D',blue='#286580',sky='#E2EFF4',gold='#FFE5A1',fg='#19384F',green='#C9F0D8',red='#FFD1D2',yellow='#FFEBAD'
const N=d.rows.length,E=N+12,T=d.prices.length+5
const col=n=>n<=26?String.fromCharCode(64+n):'A'+String.fromCharCode(64+n-26)
const g=(sh,r)=>sh.getRange(r), val=(sh,r,x)=>g(sh,r).values=[[x]], f=(sh,r,x)=>g(sh,r).formulas=[['='+x]]
const put=(sh,r,arr)=>sh.getRangeByIndexes(r-1,1,1,arr.length).values=[arr]
const font=(bold=false,color=fg,size=10)=>({name:'Calibri',size,bold,color})
const bar=(sh,range,fill=dark)=>{let b=g(sh,range);b.format.fill=fill;b.format.font=font(true,'#FFFFFF');b.format.rowHeight=24;b.format.horizontalAlignment='center';b.format.wrapText=true}
function init(sh,widths,end,title,sub,head,headers){
 sh.showGridLines=false
 let last=col(widths.length+1),area=g(sh,'A1:'+last+end)
 area.format.font=font();area.format.verticalAlignment='center';area.format.rowHeight=17
 g(sh,'A1').format.columnWidth=2.83
 widths.forEach((v,i)=>{g(sh,col(i+2)+'1').format.columnWidth=v})
 sh.tabColor=sh===s?'#0E776D':sh===t||sh===a?'#B57A15':blue
 val(sh,'B2',title);val(sh,'B3',sh.name);val(sh,'C3',sub)
 g(sh,'B2:'+last+'2').format.borders={bottom:{style:'thin',color:'#82AFBE'}}
 g(sh,'B2').format.font=font(true,dark,14);g(sh,'B2').format.rowHeight=28
 g(sh,'B3').format.font=font(true,blue);g(sh,'C3').format.font=font(false,blue)
 g(sh,'B4').format.rowHeight=7
 put(sh,head,headers);bar(sh,'B'+head+':'+last+head);g(sh,'B'+head).format.rowHeight=31
 sh.freezePanes.freezeRows(head)
 if(end<500)for(let i=head+1;i<=end;i+=2)g(sh,'B'+i+':'+last+i).format.fill='#EFF5F8'
}
function input(sh,ref){let v=g(sh,ref);v.format.fill=gold;v.format.font=font(true,'#794A06');v.format.horizontalAlignment='center'}
function integer(sh,ref,min,max){sh.dataValidations.add({range:ref,rule:{type:'whole',operator:'between',formula1:min,formula2:max}})}
function yesno(sh,ref){g(sh,ref).dataValidation={rule:{type:'list',values:['Нет','Да']}}}
function cf(sh,ref,expr,fill,color){g(sh,ref).conditionalFormats.addCustom(expr,{fill,font:{bold:true,color}})}
function num(sh,r,n='#,##0.00'){g(sh,r).setNumberFormat(n)}
const stamp=d.source_date.split('-').reverse().join('.')
init(s,[25,10,10,11,11,21,26,12,16,12,18,11,28,12,10,10,32],E,'Закупка компонентов на партию','Санкт-Петербург   /   юрлицо   /   цены в рублях на '+stamp,12,
 ['По BOM','На плату','Запас','Нужно','Заказать','Магазин','К закупке','₽ / шт.','Сумма, ₽','До СПб, дн.','Проверка','Лишние','Изготовитель','Строка цен','Код','Цены','Позиции'])
init(t,[23,15,17,16,16,16,17,18,19,17],25,'Доставка и условия оплаты','Рабочие дни до Санкт-Петербурга. Тариф за одну отправку, включая налоги.',5,
 ['Поставщик','Мин. счёт, ₽','СДЭК, ₽','Деловые линии, ₽','Перевозка, дн.','Срок сверён','Тариф, ₽','Детали, ₽','Стоимость с ТК, ₽','Позиций'])
init(a,[27,30,16,27,19,19,18],Math.max(7,d.alts.length+6),'Допуск аналогов к расчёту','Сначала проверьте документацию и схему. «Да» разрешает выбор по цене.',6,
 ['По BOM','Кандидат','Разрешить','Источник','Потребность','Выбран','Карточка'])
init(p,[25,25,22,32,12,12,12,10,13,28,14,12,13,12,16,16,16],T,'Цены и пороги количества','Одна строка на ценовую ступень. Срок подготовки в L можно уточнить у поставщика.',5,
 ['По BOM','Артикул','Магазин','Изготовитель','Остаток','От, шт.','До, шт.','Шаг','Цена, ₽','Условия склада','До отправки, дн.','Нужно','Заказать','До СПб, дн.','Партия, ₽','В срок, ₽','Источник'])
init(k,[10,34,11,15,17,17,17,16,15,16,14,16,16],20,'Сравнение корзин','Сначала учитывается число закрытых позиций. При равном охвате выбирается меньшая сумма.',5,
 ['Код','Магазины','Строк','Детали, ₽','Электронщик','Платан','Промэлектроника','ICdarom','ТК, ₽','Расходы, ₽','Минимумы','Охват','К выбору, ₽'])
const vendors=d.vendors
init(h,[25,...Array(38).fill(13)],N+5,'Выбор поставщика по каждой позиции','Сумма партии, строка цены, затем стоимость и код магазина для 15 комбинаций.',5,
 ['Артикул',...vendors,...vendors.map((v,i)=>'Строка '+(i+1)),...Array.from({length:15},(_,i)=>'Сумма '+(i+1)),...Array.from({length:15},(_,i)=>'Код '+(i+1))])
for(let i=0;i<4;i++){
 let n=i+6
 put(t,n,[vendors[i],d.minima[i],...(d.rates?.[i]??[null,null]),d.transit,'Нет'])
 f(t,'H'+n,'IF(COUNT(D'+n+':E'+n+')=0,"",MIN(D'+n+':E'+n+'))')
 f(t,'I'+n,'SUMIF(Заказ!$G$13:$G$'+E+',B'+n+',Заказ!$J$13:$J$'+E+')')
 f(t,'J'+n,'IF(OR(I'+n+'=0,H'+n+'=""),"",I'+n+'+H'+n+')')
 f(t,'K'+n,'COUNTIF(Заказ!$G$13:$G$'+E+',B'+n+')')
}
num(t,'C6:E9');num(t,'H6:J9');input(t,'C6:G9');t.dataValidations.add({range:'C6:E9',rule:{type:'decimal',operator:'between',formula1:0,formula2:1000000000}});integer(t,'F6:F9',0,365);yesno(t,'G6:G9')
for(const [n,txt] of [[11,'Как учитывать доставку'],[12,'Внесите полную цену перевозки в D или E. При двух тарифах выбирается меньший. Ноль означает бесплатную доставку.'],[13,'До заполнения тарифа для каждого из четырёх магазинов сравниваются только суммы за детали. Пустая ячейка означает «неизвестно».'],[14,'Для каждого поставщика задано '+d.transit+' рабочих дней перевозки. Измените F при необходимости и подтвердите срок в G.'],[15,'Срок до СПб равен подготовке на складе плюс перевозка. Лимит в «Заказе» исключает строки без числового срока.'],[16,'В «Ценах» можно внести подтверждённый срок в L. Наличие или дата прихода на склад сами по себе не задают срок отправки.'],[17,'Промэлектроника и Платан требуют проверки кратности. Для ICdarom используется верхняя граница срока комплектации.'],[18,'Правила выбора'],[19,'Для каждой комбинации выбирается самая дешёвая допустимая партия по строке. Корзины ниже минимального счёта исключаются.'],[20,'Если минимум неизвестен, сумма остаётся предварительной. Произвольный добор и дробление одной позиции по складам не выполняются.'],[21,'Цены с предъявленным НДС. ICdarom выставляет счёт без НДС. Тариф и срок должны относиться к одному и тому же перевозчику.'],[22,'Снимок на '+stamp+'. Для новых цен запустите генератор заново. Предложения без цены на партию в калькулятор не включены.'],[23,'Коды магазинов'],[24,'Э — Электронщик, П — Платан, Пр — Промэлектроника, И — ICdarom. Строки на листе «Цены» не сортируйте.']]){
 val(t,'B'+n,txt);if([11,18,23].includes(n)){g(t,'B'+n+':K'+n).format.fill=sky;g(t,'B'+n).format.font=font(true,blue)}
}
for(const [ref,x] of Object.entries({B5:'Количество устройств',C5:d.boards,B6:'Макс. срок, раб. дн.',B7:'Лишних на строку, %',E5:'Детали, ₽',E6:'Доставка, ₽',E7:'Сумма, ₽',H5:'Позиции с ценой',H6:'Без предложения',H7:'Сумма на плату, ₽',K5:'Набор',K6:'Строк',K7:'Тарифы',B9:'Подтверждено',G9:'Проверить',J9:'Недоступно',B10:'Пустой срок или лимит излишка снимает ограничение. Срок включает перевозку до СПб по листу «Условия» (по умолчанию '+d.transit+' раб. дн.).',B11:'Жёлтый статус требует проверки срока, минимума, кратности, лишних штук или замены. Строки без цены в сумму не входят.'}))val(s,ref,x)
if(d.extra!=null)val(s,'C7',d.extra)
g(s,'B5:L7').format.rowHeight=23
s.mergeCells('B8:G8');s.mergeCells('H8:L8')
g(s,'B8:L8').format.font=font(true,blue);g(s,'B8:L8').format.rowHeight=21
f(s,'B8','IF(I6>0,"Неполная сумма • без цены: "&I6&" из "&L6,"Все позиции оценены")&IF(L7="Включены"," • с доставкой"," • без доставки")')
cf(s,'B8:G8','$I$6>0','#FCE7E0','#942C25')
f(s,'H8','IF(I5=0,"Нет доступных позиций",IF(COUNT(K13:K'+E+')=I5,"До СПб по выбору, раб. дн. — "&MAX(K13:K'+E+'),"Неизвестен срок до СПб для "&(I5-COUNT(K13:K'+E+'))&" поз."))')
for(let r of ['B5:B7','E5:E7','H5:H7','K5:K7']){g(s,r).format.font=font(true,blue)}
input(s,'C5:C7');integer(s,'C5',1,1000000);integer(s,'C6:C7',0,1000000)
for(let r of ['F5:G5','F6:G6','F7:G7','I5:J5','I6:J6','I7:J7']){s.mergeCells(r);g(s,r).format.fill=sky;g(s,r).format.font=font(true,dark,11);g(s,r).format.horizontalAlignment='center'}
for(let [r,fill] of [['B9',green],['G9',yellow],['J9',red]])g(s,r).format.fill=fill
val(s,'C9','Артикул, цена и остаток совпадают')
val(s,'H9','Есть допущения')
val(s,'K9','Нет подходящей партии')
g(s,'B10:B11').format.font=font(false,blue)
f(s,'L5','IF(COUNT(Корзины!N6:N20)=0,0,MATCH(MIN(Корзины!N6:N20),Корзины!N6:N20,0))')
val(s,'L6',N)
f(s,'L7','IF(COUNT(Условия!H6:H9)=4,"Включены","Уточнить")')
f(s,'I5','COUNT(J13:J'+E+')');f(s,'I6','L6-I5')
f(s,'F5','IF(I5=0,"",SUM(J13:J'+E+'))')
f(s,'F6','IF(OR(I5=0,L7<>"Включены"),"",SUMIF(Условия!I6:I9,">0",Условия!H6:H9))')
f(s,'F7','IF(OR(I5=0,F6=""),"Уточнить",F5+F6)')
f(s,'I7','IF(OR(I5=0,C5<=0),"",IF(COUNT(F7)=1,F7,F5)/C5)')
num(s,'F5:G7');num(s,'I7:J7')
cf(s,'I6','I6>0',red,'#941E24')
val(s,'M5','Ввод');val(s,'N5','Янтарные ячейки')
f(s,'N6','IF(I6>0,"Частичный расчёт","Все строки оценены")')
f(s,'N7','IF(L7="Включены","С доставкой","Без доставки")')
if(d.alts.length){
 d.alts.forEach(([orig,other,gate,from,url,i],j)=>{
  let n=j+7
  put(a,n,[orig,other,gate,from]);f(a,'F'+n,'Заказ!E'+(i+13));f(a,'G'+n,'IF(Заказ!H'+(i+13)+'=C'+n+',"Да","Нет")');if(url)val(a,'H'+n,'Источник')
 })
 input(a,'D7:D'+(d.alts.length+6));yesno(a,'D7:D'+(d.alts.length+6))
 cf(a,'G7:G'+(d.alts.length+6),'G7="Да"',yellow,'#714400')
}else val(a,'B7','Нет сопоставимых замен')
val(a,'B5','Разрешайте только проверенные замены. Пустое поле и «Нет» сохраняют исходный артикул.')

const fillfx=(sheet,row,c,arr)=>sheet.getRangeByIndexes(row-1,c-1,arr.length,arr[0].length).formulas=arr.map(r=>r.map(x=>'='+x))
d.rows.forEach((r,i)=>{
 let n=i+13
 put(s,n,[r.mpn,r.per,r.reserve])
 f(s,'E'+n,'IF(AND(COUNT($C$5)=1,$C$5>=1,INT($C$5)=$C$5,COUNT(C'+n+':D'+n+')=2),C'+n+'*$C$5+D'+n+',"")')
 val(s,'R'+n,r.issues?r.issues+'  '+r.spec:r.refs)
})
let arr=d.prices.map(x=>x.slice(0,11))
p.getRangeByIndexes(5,1,arr.length,11).values=arr
p.getRangeByIndexes(5,17,arr.length,1).values=arr.map(()=>['Открыть'])
input(p,'L6:L'+T);integer(p,'L6:L'+T,0,3650)
num(p,'J6:J'+T,'0.0000');num(p,'P6:Q'+T);num(p,'F6:I'+T,'#,##0')
g(p,'R6:R'+T).format.font=font(true,blue)
const formulas=d.prices.map((x,j)=>{
 let n=j+6,v=x[12]+6,i=x[14]+13,gate=x[13]?',Замены!D'+x[13]+'="Да"':''
 return ['Заказ!E'+i,'ROUNDUP(MAX(G'+n+',M'+n+')/I'+n+',0)*I'+n,
 'IF(COUNT(L'+n+',Условия!F'+v+')=2,L'+n+'+Условия!F'+v+',"")',
 'IF(AND(M'+n+'>0,COUNT(M'+n+')=1,N'+n+'<=H'+n+',N'+n+'<=F'+n+',OR(Заказ!$C$7="",100*(N'+n+'-M'+n+')<=Заказ!$C$7*M'+n+')'+gate+'),ROUND(N'+n+'*J'+n+',2),"")',
 'IF(OR(Заказ!$C$6="",AND(COUNT(O'+n+')=1,O'+n+'<=Заказ!$C$6)),P'+n+',"")']
})
fillfx(p,6,13,formulas)
const lim='1000000000000',masks=Array.from({length:15},(_,j)=>[0,1,2,3].filter(i=>((j+1)>>i)&1))
let hf=d.rows.map((r,j)=>{
 let n=j+6, prices=[],idx=[],sum=[],codes=[]
 for(let i=0;i<4;i++){
 let [lo,hi]=r.ranges[i],ref='Цены!Q'+lo+':Q'+hi,c=col(3+i)+n
 prices.push(lo>hi?lim:'IF(COUNT('+ref+')=0,'+lim+',MIN('+ref+'))')
 idx.push(lo>hi?'0':'IF('+c+'='+lim+',0,MATCH('+c+','+ref+',0)+'+(lo-1)+')')
 }
 masks.forEach((mask,m)=>{
 let z=col(11+m)+n
 sum.push('MIN('+mask.map(i=>col(3+i)+n).join(',')+')')
 codes.push('IF('+z+'='+lim+',0,'+mask.reduceRight((expr,i)=>'IF('+col(3+i)+n+'='+z+','+(i+1)+','+expr+')','0')+')')
 })
 return ['Заказ!B'+(j+13),...prices,...idx,...sum,...codes]
})
fillfx(h,6,2,hf)
num(h,'C6:F'+(N+5),'[>=1000000000000]"-";#,##0.00');num(h,'K6:Y'+(N+5),'[>=1000000000000]"-";#,##0.00')
masks.forEach((mask,m)=>{
 let n=m+6,range=c=>'Подбор!'+c+'6:'+c+(N+5),amount=range(col(11+m)),code=range(col(26+m))
 put(k,n,[m+1,mask.map(i=>['Э','П','Пр','И'][i]).join(' + ')])
 let items=[0,1,2,3].map(i=>'SUMIF('+code+','+(i+1)+','+amount+')')
 let tests=[0,1,2,3].map(i=>'OR('+col(6+i)+n+'=0,'+col(6+i)+n+'>=Условия!C'+(i+6)+')')
 let ship=[0,1,2,3].map(i=>'IF('+col(6+i)+n+'>0,Условия!H'+(i+6)+',0)')
 fillfx(k,n,4,[['COUNTIF('+code+',">0")','SUM(F'+n+':I'+n+')',...items,'IF(Заказ!L7="Включены",'+ship.join('+')+',"")','SUM(E'+n+',J'+n+')','IF(AND('+tests.join(',')+'),"Да","Нет")','IF(L'+n+'="Да",D'+n+',0)','IF(AND(M'+n+'>0,M'+n+'=MAX(M6:M20)),K'+n+',"")']])
})
num(k,'E6:K20');num(k,'N6:N20')
cf(k,'N6:N20','AND(COUNT(N6)=1,N6=MIN($N$6:$N$20))',green,'#0B5B39')
cf(k,'L6:L20','L6="Нет"',red,'#891922')
d.rows.forEach((r,i)=>{
 let n=i+13,hn=i+6
 let pick=c=>'INDEX(Цены!'+c+'$6:'+c+'$'+T+',O'+n+'-5)'
 let price=c=>'IF(O'+n+'=0,"",'+pick(c)+')'
 let ref='Подбор!Z'+hn+':AN'+hn
 f(s,'P'+n,'IF($L$5=0,0,INDEX('+ref+',1,$L$5))')
 f(s,'O'+n,'IF(P'+n+'=0,0,INDEX(Подбор!G'+hn+':J'+hn+',1,P'+n+'))')
 let lo=r.ranges[0][0],hi=r.ranges[3][1]
 f(s,'Q'+n,lo>hi?'0':'COUNT(Цены!P'+lo+':P'+hi+')')
 let why=r.issues?'"Сверить BOM"':'IF(Q'+n+'=0,"Нет партии",IF(MIN(Подбор!C'+hn+':F'+hn+')='+lim+',"Нет срока","Мин. счёт"))'
 let state='IF(O'+n+'=0,'+why+',IF(H'+n+'<>B'+n+',"Замена",IF(OR(M'+n+'>0,K'+n+'="",P'+n+'=2,P'+n+'=3,AND($C$6<>"",INDEX(Условия!G$6:G$9,P'+n+')<>"Да")),"Проверить","Подтверждено")))'
 fillfx(s,n,6,[[price('N'),price('D'),price('C'),price('J'),price('P'),price('O'),state,'IF(O'+n+'=0,"",F'+n+'-E'+n+')',price('E')]])
})
num(s,'E13:F'+E,'#,##0');num(s,'I13:I'+E,'0.0000');num(s,'J13:J'+E);num(s,'M13:M'+E,'#,##0');num(s,'O13:O'+E,'0;-0;"–"')
for(let area of ['B13:B'+E,'L13:L'+E]){
 cf(s,area,'$L13="Подтверждено"',green,'#105B38');cf(s,area,'OR($L13="Проверить",$L13="Замена",$L13="Сверить BOM")',yellow,'#784800');cf(s,area,'OR($L13="Нет партии",$L13="Нет срока",$L13="Мин. счёт")',red,'#911D2B')
}
cf(s,'M13:M'+E,'AND(COUNT(M13)=1,M13>=E13)',red,'#912532')
cf(s,'H13:H'+E,'$L13="Замена"',yellow,'#784800')
g(s,'B13:B'+E).format.font=font(true)
input(s,'C13:D'+E);integer(s,'C13:C'+E,1,100000);integer(s,'D13:D'+E,0,100000)
g(s,'G13:H'+E).format.horizontalAlignment='left'
for(let sh of [s,t,a,p,k,h])g(sh,'A1').format.columnWidth=2.83
console.log('model',N,T)
w.recalculate()
console.log('calculated')
console.log((await w.inspect({kind:'table',range:'Заказ!B5:L7',include:'values,formulas',tableMaxRows:3,tableMaxCols:11,maxChars:650})).ndjson)
const out=await SpreadsheetFile.exportXlsx(w);await out.save(path.join(wd,'raw.xlsx'))
if(process.env.RU_PREVIEW){
 const pic=await w.render({sheetName:'Заказ',range:'A1:M19',scale:.85,format:'png'})
 await fs.writeFile(path.join(wd,'front.png'),new Uint8Array(await pic.arrayBuffer()))
}


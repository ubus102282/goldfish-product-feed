"""Refresh only the already-approved public ECShop offers; never guess variants."""
from pathlib import Path
from datetime import datetime,timezone
import argparse,csv,re,json,time,xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parent
BASE='https://dg719916.cashier.ecpay.com.tw/product/'
NS='http://base.google.com/ns/1.0'
g=lambda x:f'{{{NS}}}{x}'
ET.register_namespace('g',NS)

def norm(s):return re.sub(r'\s+','',s or '')
def parse_facts(text,option_list,groups,image,expected):
    if groups>1 or len(option_list)>1: return None,'已變成多規格'
    if norm(' | '.join(option_list))!=norm(expected['option']):return None,'規格已變動'
    if image!=expected['source_image']:return None,'主圖已變動，需重新確認'
    top=text.split('商品資訊',1)[0]
    if re.search(r'NT\$\s*[\d,]+(?:\.\d+)?\s*[~～]\s*NT\$',top):
        return None,'區間價'
    price=re.search(r'NT\$\s*([\d,]+(?:\.\d+)?)',top)
    stock=re.search(r'剩餘\s*([\d,]+)\s*個',top)
    if not price:return None,'價格無法確認'
    if stock:
        availability='in_stock' if int(stock.group(1).replace(',',''))>0 else 'out_of_stock'
    elif re.search(r'已售完|商品售完|缺貨|補貨中',top):
        availability='out_of_stock'
    else:return None,'庫存無法確認'
    amount=price.group(1).replace(',','')
    if float(amount)<=0:return None,'價格不合理'
    return {'price':amount+' TWD','availability':availability},''

def write_report(p,records,success):
    p.write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'published':success,'items':records},ensure_ascii=False,indent=2),encoding='utf-8')
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--test',action='store_true');args=ap.parse_args()
    from playwright.sync_api import sync_playwright
    with (ROOT/'public_products.csv').open(encoding='utf-8-sig',newline='') as f:meta={x['id']:x for x in csv.DictReader(f)}
    catalog=ET.parse(ROOT/'approved_catalog.xml');channel=catalog.getroot().find('channel')
    items=channel.findall('item')
    if len(items)!=len(meta) or len(items)!=len({i.findtext(g('id')) for i in items}):raise ValueError('核准清單與基準 Feed 不一致')
    records=[];results={};failed=0
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(viewport={'width':1350,'height':900})
        for item in items[:3] if args.test else items:
            id=item.findtext(g('id'));url=item.findtext(g('link'));reason=''
            try:
                if url!=BASE+id:raise ValueError('網址不符')
                response=page.goto(url,wait_until='domcontentloaded',timeout=60000)
                if response is None or response.status!=200 or page.url!=url:raise ValueError('商品頁未成功開啟')
                page.locator('#product').get_by_text('商品資訊',exact=True).wait_for(timeout=15000)
                facts=page.evaluate("""()=>({image:document.querySelector('meta[property="og:image"]')?.content||'',options:[...document.querySelectorAll('#product .spb-radio label')].map(x=>x.textContent.trim()),groups:document.querySelectorAll('#product dl .spb-list').length})""")
                if len(facts['options'])==1 and facts['groups']<=1:
                    page.locator('#product .spb-radio label').first.click(timeout=5000);page.wait_for_timeout(700)
                v,reason=parse_facts(page.locator('#product').inner_text(),facts['options'],facts['groups'],facts['image'],meta[id])
                if v:results[id]=v
            except Exception as e:
                failed+=1;reason='讀取異常：'+str(e)[:200]
            records.append({'id':id,'status':'updated' if id in results else 'hold','reason':reason})
            print(id,'OK' if id in results else reason,flush=True)
            time.sleep(.5)
        browser.close()
    report=ROOT/'update_report.json'
    if args.test:write_report(report,records,False);print('測試完成，不修改 feed.xml');return
    # Site outage or mass parse failures: do not overwrite a healthy feed with incomplete data.
    if not results or failed>=max(3,len(items)*.15) or len(results)<len(items)*.75:
        write_report(report,records,False);raise RuntimeError('大量商品無法驗證；保留上次成功 Feed，請人工檢查')
    # Individually confirmed problematic items are omitted; they are retried from immutable catalog next run.
    for item in items:
        id=item.findtext(g('id'))
        if id not in results:channel.remove(item);continue
        for key,value in results[id].items():
            item.find(g(key)).text=value
    tmp=ROOT/'feed.tmp';catalog.write(tmp,encoding='utf-8',xml_declaration=True)
    verified=ET.parse(tmp).findall('./channel/item')
    assert len(verified)==len(results)==len({i.findtext(g('id')) for i in verified})
    tmp.replace(ROOT/'feed.xml');write_report(report,records,True)
    print(f'成功產生 {len(verified)} 件，暫緩 {len(items)-len(verified)} 件')
if __name__=='__main__':main()

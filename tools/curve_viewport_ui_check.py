# 文件职责：模拟慢请求，验证缩放平移期间保留曲线及真正的空数据提示。
"""Regression for continuous curves while viewport frame requests are pending."""
from phase2_ui_check import main, wait_for
from phase3_ui_check import stage_three


def check(api, session, output, checks):
    stage_three(api, session, output, checks)
    evaluate = session.evaluate
    evaluate("""window.__curveFetch=window.fetch;window.__curveRequests=0;
      window.fetch=(url,options)=>String(url).includes('/frames?')
        ? (window.__curveRequests++,new Promise(resolve=>setTimeout(resolve,300)).then(()=>window.__curveFetch(url,options)))
        : window.__curveFetch(url,options);
      window.__curveGaps=[];
      window.__curveObserver=new MutationObserver(()=>{
        if(!document.querySelector('.curve-plot svg') || document.querySelector('.curve-plot .dock-empty'))
          window.__curveGaps.push(document.querySelector('.curve-plot')?.textContent);
      });
      window.__curveObserver.observe(document.querySelector('.curve-plot'),{subtree:true,childList:true});
      document.querySelector('[title="放大时间视图"]').click();
    """)
    wait_for(lambda: evaluate('window.__curveRequests>0'))
    assert evaluate("!!document.querySelector('.curve-plot svg') && !document.querySelector('.curve-plot .dock-empty')")
    evaluate("document.querySelector('[title=\"时间范围向右移动\"]').click()")
    wait_for(lambda: evaluate('window.__curveRequests>1'))
    # Await a final successful replacement, not just the delayed request start.
    evaluate("new Promise(resolve=>setTimeout(resolve,500))")
    assert evaluate('window.__curveGaps') == []
    checks.append('zoom and pan retain SVG without flashing empty-state text during slow requests')
    evaluate("""window.__curveObserver.disconnect();
      window.fetch=(url,options)=>String(url).includes('/frames?')
        ? Promise.resolve(new Response('[]',{headers:{'Content-Type':'application/json'}}))
        : window.__curveFetch(url,options);
      document.querySelector('[title="时间范围向左移动"]').click();""")
    wait_for(lambda: evaluate("document.querySelector('.curve-plot .dock-empty')?.textContent.includes('当前时间范围')"))
    checks.append('genuinely empty server result still displays the correct empty state')
    evaluate('window.fetch=window.__curveFetch')
    assert evaluate('window.__uiErrors') == []


if __name__ == '__main__':
    main(check)

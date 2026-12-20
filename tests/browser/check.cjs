const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { source } = require("axe-core");

async function run() {
  const browser = await chromium.launch({channel:"chrome"});
  try {
    const page = await browser.newPage({baseURL:"http://127.0.0.1:8500"});
    const defects = new Set();
    for (const width of [360, 390, 1366]) {
      await page.setViewportSize({width, height: 850});
      for (const route of ["/", "/register", "/login", "/books/1"]) {
        const response = await page.goto(route);
        assert.equal(response.status(), 200);
        await page.keyboard.press("Tab");
        assert.equal(await page.locator("a.skip").evaluate(e=>e===document.activeElement), true);
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1), "Overflow at "+width+" "+route);
        if (width === 390) {
          await page.evaluate(source);
          const findings = await page.evaluate(async () => {
            const result=await window.axe.run(document,{runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}});
            return result.violations.map(v=>[v.id,v.nodes.slice(0,4).map(n=>n.target.join(" "))]);
          });
          for (const item of findings) defects.add(JSON.stringify(item));
        }
      }
    }
    console.log("Browser layout and keyboard checks passed on four pages at three widths.");
    assert.deepEqual([...defects],[]);
  } finally {
    await browser.close();
  }
}
run().catch(e=>{console.error(e.message); process.exitCode=1});

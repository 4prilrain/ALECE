// 浏览器套件失败诊断：记录控制台、失败请求与非 2xx 响应，失败时连同页面状态一起输出。
const LIMIT = 40;

const watched = [];

const clip = (text, size = 240) =>
  String(text).replace(/\s+/g, " ").slice(0, size);

const pathOf = (url) => {
  try {
    return new URL(url).pathname;
  } catch {
    return clip(url, 120);
  }
};

function watch(page) {
  const record = { console: [], requestfailed: [], responses: [] };
  page.on("console", (m) => {
    if (record.console.length < LIMIT)
      record.console.push(clip(m.type() + ": " + m.text()));
  });
  page.on("requestfailed", (r) => {
    if (record.requestfailed.length < LIMIT)
      record.requestfailed.push(
        `${r.method()} ${pathOf(r.url())} ${r.failure()?.errorText || ""}`,
      );
  });
  page.on("response", (r) => {
    if (r.status() >= 400 && record.responses.length < LIMIT)
      record.responses.push(
        `${r.status()} ${r.request().method()} ${pathOf(r.url())}`,
      );
  });
  watched.push({ page, record });
}

const readState = (page) =>
  Promise.race([
    page
      .evaluate(() => {
        const one = (value, size) =>
          String(value || "")
            .replace(/\s+/g, " ")
            .slice(0, size);
        const error = document.querySelector("#error");
        return {
          ready: document.readyState,
          title: one(document.title, 80),
          startSheet: !!document.querySelector(".start-sheet"),
          welcome: !!document.querySelector("#welcome"),
          error: one(error && error.innerText, 200),
          text: one(document.body && document.body.innerText, 200),
        };
      })
      .catch((e) => ({ evaluateError: clip(e, 160) })),
    new Promise((resolve) =>
      setTimeout(() => resolve("evaluate-timeout"), 2500),
    ),
  ]);

async function dump() {
  for (const { page, record } of watched) {
    const state = await readState(page);
    console.error("[ui-diag] " + JSON.stringify({ ...record, page: state }));
  }
}

module.exports = { watch, dump };

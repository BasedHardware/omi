// Run from web/app: PLAYWRIGHT_MODULE=<path to playwright> bun ../../.agent-artifacts/ui-evidence/owner-only-memories-temporary/render-web.ts
// Temporary, delete with this folder. No credentials, app server or remote requests.
import { resolve } from "node:path";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";

const output = import.meta.dir;
const build = await mkdtemp(resolve(tmpdir(), "omi-memories-render-"));
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const api = `
const plain = ['Prefers morning meetings and keeps Fridays free','Is training for a half marathon in March','Learning Portuguese with a tutor on Tuesdays','Likes window seats on long flights'];
const own = ['Allergic to penicillin','Rent is 1,450 a month',"Mum's operation is on 12 March",'Sam has started treatment for depression'];
const more = ['Takes 50 mg of sertraline each morning','Paying off a car loan until 2028','Dad has high blood pressure'];
const row = (content, owner_only) => ({id:content,uid:'owner',content,category:'system',tags:[],visibility:'private',reviewed:true,user_review:true,created_at:'2026-10-01T12:00:00Z',updated_at:'2026-10-01T12:00:00Z',...(owner_only?{owner_only}:{})});
export async function getMemoriesPage(params) {
  if (!params.includeOwnSensitive) throw new Error('the page did not ask');
  const mode = new URLSearchParams(location.search).get('rows');
  const p = mode === 'mostly' ? plain.slice(0,2) : plain, o = mode === 'before' ? [] : mode === 'mostly' ? [...own, ...more] : own;
  const memories = [];
  for (let i=0;i<Math.max(p.length,o.length);i++){ if(p[i]) memories.push(row(p[i])); if(o[i]) memories.push(row(o[i],true)); }
  return {memories,nextCursor:null,truncated:false};
}`;
const fixtures: Record<string, string> = {
  "@/lib/api": api,
  "@/components/auth/AuthProvider": `const user={uid:'owner'}; export const useAuth=()=>({user,loading:false});`,
};
const result = await Bun.build({
  entrypoints: [resolve(output, "web.tsx")],
  outdir: build,
  target: "browser",
  plugins: [
    {
      name: "hermetic",
      setup(builder) {
        builder.onResolve({ filter: /^@\// }, ({ path }) =>
          fixtures[path]
            ? { path, namespace: "fixture" }
            : {
                path: Bun.resolveSync(
                  path.replace("@/", "./src/"),
                  process.cwd()
                ),
              }
        );
        builder.onResolve({ filter: /^react/ }, ({ path }) => ({
          path: Bun.resolveSync(path, process.cwd()),
        }));
        builder.onLoad(
          { filter: /.*/, namespace: "fixture" },
          async ({ path }) => {
            let contents = fixtures[path];
            if (path === "@/lib/api") {
              const names = [
                ...(await readFile("src/lib/api.ts", "utf8")).matchAll(
                  /^export (?:async )?(?:function|const|class) (\w+)/gm
                ),
              ].map((m) => m[1]);
              contents += names
                .filter((n) => n !== "getMemoriesPage")
                .map((n) => `\nexport async function ${n}() { return null; }`)
                .join("");
            }
            return { loader: "js", contents };
          }
        );
      },
    },
  ],
});
if (!result.success) throw new Error(result.logs.join("\n"));
const css = Bun.spawnSync([
  "bunx",
  "tailwindcss",
  "-i",
  "src/app/globals.css",
  "-o",
  `${build}/styles.css`,
  "--minify",
]);
if (css.exitCode !== 0) throw new Error(css.stderr.toString());
const styles =
  (await readFile(`${build}/styles.css`, "utf8")).replace(
    /@import\s+url\([^;]+;/g,
    ""
  ) +
  "@font-face{font-family:EvidenceSF;src:url(/font.otf)}body,.font-body,.font-display{font-family:EvidenceSF,system-ui}";
const server = Bun.serve({
  hostname: "127.0.0.1",
  port: 0,
  fetch(request) {
    const path = new URL(request.url).pathname;
    if (path === "/web.js") return new Response(Bun.file(`${build}/web.js`));
    if (path === "/styles.css")
      return new Response(styles, { headers: { "content-type": "text/css" } });
    if (path === "/font.otf")
      return new Response(
        Bun.file("../../app/test/fonts/SFPRODISPLAYREGULAR.OTF")
      );
    return new Response(
      '<!doctype html><html class="dark"><head><meta charset="utf-8"><link rel="stylesheet" href="/styles.css"></head><body><div id="root"></div><script type="module" src="/web.js"></script></body></html>',
      { headers: { "content-type": "text/html" } }
    );
  },
});
const browser = await chromium.launch();
try {
  const origin = `http://127.0.0.1:${server.port}`;
  const shot = async (
    name: string,
    rows: string,
    viewport: { width: number; height: number },
    act?: (page: any) => Promise<void>,
    rootSize?: string
  ) => {
    const page = await browser.newPage({ viewport, deviceScaleFactor: 2 });
    page.on("pageerror", (error: Error) => console.error(name, error.message));
    await page.route("**/*", (route: any) =>
      new URL(route.request().url()).origin === origin
        ? route.continue()
        : route.abort()
    );
    await page.goto(`${origin}?rows=${rows}`);
    await page.addStyleTag({
      content: `*,*::before,*::after{transition:none!important;animation:none!important}${
        rootSize ? `html{font-size:${rootSize}}` : ""
      }`,
    });
    await page
      .getByText("Prefers morning meetings and keeps Fridays free")
      .waitFor();
    const locks = await page
      .getByText("Only you can see this", { exact: true })
      .count();
    if ((rows === "before") !== (locks === 0))
      throw new Error(`${name}: ${locks} marks`);
    await act?.(page);
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: `${output}/${name}.png` });
    await page.close();
  };
  const desktop = { width: 1280, height: 900 };
  const edit = async (page: any) => {
    const card = page.locator('[id="memory-Allergic to penicillin"]').last();
    await card.hover();
    await card.getByTitle("Edit memory").click();
    await page.getByPlaceholder("Enter memory content...").waitFor();
  };
  await shot("web-list-before", "before", desktop);
  await shot("web-list-after", "after", desktop);
  await shot("web-edit", "after", desktop, edit);
  await shot("web-list-mostly-locked", "mostly", desktop);
  const search = async (page: any) => {
    await page.getByPlaceholder("Search memories...").fill("PENICILLIN");
    await page
      .getByText("Rent is 1,450 a month")
      .waitFor({ state: "detached" });
    await page.waitForTimeout(500);
  };
  await shot("web-small-phone", "after", { width: 320, height: 800 });
  const large = { width: 320, height: 1300 };
  await shot("web-small-phone-largest-text", "after", large, search, "200%");
  await shot("web-search", "after", desktop, search);
} finally {
  await browser.close();
  server.stop(true);
  await rm(build, { recursive: true, force: true });
}

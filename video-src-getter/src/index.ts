import { Handler } from 'aws-lambda';
import { chromium, Browser, Page } from 'playwright';

interface LambdaEvent {
  url?: string;
}

interface LambdaResponse {
  status: 'success' | 'error';
  srcUrl: string | null;
  message?: string;
}

const CONFIG = {
  // 広告スキップボタンの候補セレクタ（"Skip ad" を最優先）
  skipButtonSelector: [
    'text=/skip\\s*ad/i',
    'button:has-text("Skip ad")',
    'a:has-text("Skip ad")',
    'div:has-text("Skip ad")',
    'span:has-text("Skip ad")',
    'button:has-text("Skip")',
    'button:has-text("スキップ")',
    '.skip-ad',
    '[id*="skip"]',
    '[class*="skip"]',
  ].join(', '),

  // Flowplayer の本編 video タグをピンポイント指定
  targetTagSelector: 'video.fp-engine',

  adDomains: [
    'doubleclick.net',
    'googlesyndication.com',
    'adnxs.com',
    'popads.net',
    'exoclick.com',
  ],

  // 透明オーバーレイ広告を突破するための画面中央クリック最大回数
  maxOverlayClicks: 6,

  // 広告再生〜Skip ad クリック〜本編 <video class="fp-engine"> 出現を待つ最大時間（ミリ秒）
  waitSrcTimeoutMs: 90000,
};

export const handler: Handler<LambdaEvent, LambdaResponse> = async (event) => {
  const targetUrl = event.url;

  if (!targetUrl) {
    return {
      status: 'error',
      srcUrl: null,
      message: '入力JSONに "url" が指定されていません。',
    };
  }

  let browser: Browser | null = null;

  try {
    console.log('1. Launching browser...');
    browser = await chromium.launch({
      headless: true,
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
        '--disable-gpu',
        '--no-zygote',
        '--disable-blink-features=AutomationControlled',
        '--autoplay-policy=no-user-gesture-required',
      ],
    });

    const context = await browser.newContext({
      viewport: { width: 1280, height: 720 },
      userAgent:
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    });

    // 広告ドメインへの通信のみブロック
    await context.route('**/*', async (route) => {
      try {
        const reqUrl = route.request().url();
        if (CONFIG.adDomains.some((domain) => reqUrl.includes(domain))) {
          await route.abort();
        } else {
          await route.continue();
        }
      } catch {
        // 無視
      }
    });

    const page = await context.newPage();

    // ポップアップ別タブが開いたらカウントして即座に閉じる
    let popupOpenedCount = 0;
    context.on('page', async (newPage) => {
      if (newPage === page) return;
      popupOpenedCount++;
      console.log(`[POPUP] Ad tab #${popupOpenedCount} opened, closing...`);
      try {
        await newPage.close();
      } catch {
        // 無視
      }
    });

    console.log(`2. Navigating to ${targetUrl}...`);
    await page.goto(targetUrl, {
      waitUntil: 'domcontentloaded',
      timeout: 30000,
    });
    await page.waitForTimeout(2000);

    // 3. 画面中央（body）をクリックして1〜5回の別タブ広告を突破する
    console.log('3. Clicking body to clear overlay popups and start ad video...');
    for (let i = 1; i <= CONFIG.maxOverlayClicks; i++) {
      const beforePopups = popupOpenedCount;

      await page.mouse.click(640, 360);
      await page.waitForTimeout(1500);

      console.log(
        `Click #${i}: popups opened during click = ${popupOpenedCount - beforePopups}`
      );

      // 別タブが開かなくなったらループ終了
      if (popupOpenedCount === beforePopups && i >= 2) {
        console.log('Overlay popups cleared.');
        break;
      }
    }

    // 4. "Skip ad" が出現したらクリックし、<video class="fp-engine"> の src を取得
    console.log(`4. Waiting for "Skip ad" and ${CONFIG.targetTagSelector} src...`);
    const extractedUrl = await waitAndSkipAdForVideoSrc(
      page,
      CONFIG.targetTagSelector,
      CONFIG.skipButtonSelector,
      CONFIG.waitSrcTimeoutMs
    );

    if (!extractedUrl) {
      return {
        status: 'error',
        srcUrl: null,
        message: 'タイムアウト内に有効な <video class="fp-engine"> の src URL を取得できませんでした。',
      };
    }

    console.log(`5. Successfully extracted video src: ${extractedUrl}`);
    return {
      status: 'success',
      srcUrl: extractedUrl,
    };
  } catch (error: unknown) {
    const errorMessage =
      error instanceof Error ? error.message : '不明なエラーが発生しました';
    console.error('[ERROR]', errorMessage);
    return {
      status: 'error',
      srcUrl: null,
      message: errorMessage,
    };
  } finally {
    if (browser) {
      await browser.close();
    }
  }
};

/**
 * "Skip ad" をクリックした後に <video class="fp-engine"> にセットされる本編 src を取得する
 */
async function waitAndSkipAdForVideoSrc(
  page: Page,
  targetSelector: string,
  skipSelector: string,
  timeoutMs: number
): Promise<string | null> {
  const startTime = Date.now();
  const adVideoSrcs = new Set<string>();
  let skipClicked = false;

  while (Date.now() - startTime < timeoutMs) {
    const currentSrcs = await getAllFrameVideoSrcs(page, targetSelector);

    // スキップ前は広告動画の src として記録（同じタグを使い回して src だけ差し替えるプレイヤー対策）
    if (!skipClicked) {
      currentSrcs.forEach((src) => adVideoSrcs.add(src));
    }

    // "Skip ad" ボタン（全フレーム対象）を探してクリック
    const clickedNow = await tryClickSkipAdInFrames(page, skipSelector);
    if (clickedNow) {
      console.log('[SKIP] Clicked "Skip ad" button!');
      skipClicked = true;
      await page.waitForTimeout(1500);
      continue;
    }

    // スキップ後、video.fp-engine に有効な http(s) の src が入っていれば返す
    if (skipClicked) {
      for (const src of currentSrcs) {
        if (!adVideoSrcs.has(src) && !isLikelyAdUrl(src)) {
          return src;
        }
      }
      // 広告時は別タグで本編が <video class="fp-engine"> として新規出現するパターンの場合
      if (currentSrcs.length > 0 && adVideoSrcs.size === 0) {
        const valid = currentSrcs.find((src) => !isLikelyAdUrl(src));
        if (valid) return valid;
      }
    } else {
      // 広告が出ずに最初から本編の <video class="fp-engine"> がロードされた場合（12秒経過後）
      if (Date.now() - startTime > 12000 && currentSrcs.length > 0) {
        const nonAd = currentSrcs.find((src) => !isLikelyAdUrl(src));
        if (nonAd) return nonAd;
      }
    }

    await page.waitForTimeout(1000);
  }

  return null;
}

/**
 * メインページおよび全 iframe 内の <video class="fp-engine"> から src を取得する
 */
async function getAllFrameVideoSrcs(page: Page, selector: string): Promise<string[]> {
  const results: string[] = [];

  for (const frame of page.frames()) {
    try {
      const locators = frame.locator(selector);
      const count = await locators.count();

      for (let i = 0; i < count; i++) {
        const el = locators.nth(i);
        let src = await el.getAttribute('src');
        if (!src) {
          const sourceEl = el.locator('source').first();
          if ((await sourceEl.count()) > 0) {
            src = await sourceEl.getAttribute('src');
          }
        }
        if (!src) {
          src = await el.evaluate((v: HTMLVideoElement) => v.currentSrc).catch(() => null);
        }

        if (src && (src.startsWith('http://') || src.startsWith('https://'))) {
          results.push(src);
        }
      }
    } catch {
      // フレーム破棄時は無視
    }
  }

  return results;
}

/**
 * 全フレームから可視状態の "Skip ad" 要素を探してクリックする
 */
async function tryClickSkipAdInFrames(page: Page, skipSelector: string): Promise<boolean> {
  for (const frame of page.frames()) {
    try {
      const skipButtons = frame.locator(skipSelector);
      const count = await skipButtons.count();

      for (let i = 0; i < count; i++) {
        const btn = skipButtons.nth(i);
        if (await btn.isVisible().catch(() => false)) {
          await btn.click({ timeout: 1500, force: true }).catch(() => { });
          return true;
        }
      }
    } catch {
      // 無視
    }
  }
  return false;
}

function isLikelyAdUrl(url: string): boolean {
  const lower = url.toLowerCase();
  const adKeywords = ['doubleclick', 'googlesyndication', 'adserver', '/ads/', 'preroll', 'vast'];
  return adKeywords.some((kw) => lower.includes(kw));
}

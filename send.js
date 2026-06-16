#!/usr/bin/env node
/**
 * Live-отправка через WhatsApp Web (whatsapp-web.js).
 * Вызывается из Python, принимает JSON через stdin: { "phone": "+7...", "message": "..." }
 */
const { Client, LocalAuth } = require('whatsapp-web.js');
const qrcode = require('qrcode-terminal');
const fs = require('fs');
const path = require('path');

const SESSION_PATH = process.env.WWEBJS_SESSION_PATH || path.join(__dirname, '.wwebjs_auth');
const USER_DATA_DIR = process.env.WWEBJS_USER_DATA_DIR || SESSION_PATH;
const DEBUG = !!(process.env.WWEBJS_DEBUG && (process.env.WWEBJS_DEBUG === '1' || process.env.WWEBJS_DEBUG.toLowerCase() === 'true'));
const POST_SEND_WAIT_SECONDS = Number(process.env.WWEBJS_POST_SEND_WAIT_SECONDS || 3);

function findBrowserExecutable() {
  const candidates = [
    process.env.CHROME_PATH,
    process.env.PUPPETEER_EXECUTABLE_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    path.join(process.env.LOCALAPPDATA || '', 'Google', 'Chrome', 'Application', 'chrome.exe'),
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return null;
}

function buildPuppeteerConfig() {
  const headlessEnv = process.env.WWEBJS_HEADLESS;
  const headless = headlessEnv === undefined ? true : !(headlessEnv.toLowerCase() === 'false' || headlessEnv === '0');

  const config = {
    headless: headless,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
  };

  const executablePath = findBrowserExecutable();
  if (executablePath) {
    config.executablePath = executablePath;
  }

  return config;
}

function readStdin() {
  return new Promise((resolve, reject) => {
    let data = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', chunk => { data += chunk; });
    process.stdin.on('end', () => {
      try {
        resolve(JSON.parse(data));
      } catch (e) {
        reject(new Error('Невалидный JSON во stdin: ' + e.message));
      }
    });
    process.stdin.on('error', reject);
  });
}

function phoneToChatId(phone) {
  const digits = phone.replace(/\D/g, '');
  if (!digits) throw new Error('Пустой номер телефона');
  return digits + '@c.us';
}

async function main() {
  const input = await readStdin();
  const { phone, message } = input;

  if (!phone || !message) {
    console.log(JSON.stringify({ ok: false, error: 'Требуются поля phone и message' }));
    process.exit(1);
  }

  let chatId;
  try {
    chatId = phoneToChatId(phone);
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: e.message }));
    process.exit(1);
  }

    const client = new Client({
      authStrategy: new LocalAuth({ dataPath: USER_DATA_DIR }),
      puppeteer: buildPuppeteerConfig(),
    });

  let qrShown = false;

  client.on('qr', qr => {
    if (!qrShown) {
      qrShown = true;
      console.error('Отсканируйте QR-код WhatsApp (только при первом запуске):');
      qrcode.generate(qr, { small: true });
    }
  });

  client.on('auth_failure', msg => {
    console.log(JSON.stringify({ ok: false, error: 'Ошибка авторизации WhatsApp: ' + msg }));
    process.exit(1);
  });

  await new Promise((resolve, reject) => {
    client.on('ready', () => {
      if (DEBUG) {
        try {
          console.error('client ready, info=', client.info);
        } catch (e) {
          console.error('client ready (info unavailable)');
        }
      }
      resolve();
    });
    client.on('disconnected', reason => {
      reject(new Error('Соединение разорвано: ' + reason));
    });
    // Attach ack listener to observe message delivery status (if supported)
    try {
      client.on('message_ack', (msg, ack) => {
        if (!DEBUG) return;
        try {
          const id = msg && msg.id && msg.id._serialized ? msg.id._serialized : null;
          console.error(`message_ack id=${id} ack=${ack}`);
        } catch (e) {
          console.error('message_ack error', String(e));
        }
      });
    } catch (_) {
      // ignore if event not available in this library version
    }
    client.initialize().catch(reject);
  });

  try {
    const isRegistered = await client.isRegisteredUser(chatId);
    if (DEBUG) console.error(`isRegistered=${isRegistered} chatId=${chatId}`);
    if (!isRegistered) {
      console.log(JSON.stringify({
        ok: false,
        error: `Номер ${phone} не зарегистрирован в WhatsApp`,
      }));
      await client.destroy();
      process.exit(1);
    }

    const sentMsg = await client.sendMessage(chatId, message);
    try {
      const sentId = sentMsg && sentMsg.id && sentMsg.id._serialized ? sentMsg.id._serialized : null;
      const body = sentMsg && sentMsg.body ? sentMsg.body : null;
      const from = sentMsg && sentMsg.from ? sentMsg.from : null;
      const to = sentMsg && sentMsg.to ? sentMsg.to : null;
      const ack = (typeof sentMsg.ack !== 'undefined') ? sentMsg.ack : null;
      if (DEBUG) console.error(`sent id=${sentId} from=${from} to=${to} ack=${ack} body=${body}`);
      console.log(JSON.stringify({ ok: true, detail: 'Сообщение доставлено в WhatsApp', id: sentId }));
      // Wait a short time after send to give WhatsApp Web a chance to flush the message before ending the session.
      if (POST_SEND_WAIT_SECONDS > 0) {
        if (DEBUG) console.error(`waiting ${POST_SEND_WAIT_SECONDS}s after send before shutting down`);
        await new Promise(r => setTimeout(r, POST_SEND_WAIT_SECONDS * 1000));
      }
      // Diagnostic: fetch chat and recent messages to confirm message presence and ack updates
      if (DEBUG && sentId) {
        try {
          const chat = await client.getChatById(chatId);
          try {
            const recent = await chat.fetchMessages({ limit: 10 });
            console.error('recent messages:', recent.map(m => ({ id: m.id && m.id._serialized, body: m.body, from: m.from, ack: m.ack })));
          } catch (e) {
            console.error('fetchMessages failed', String(e));
          }

          // Poll for ack update a few times
          for (let i = 0; i < 8; i++) {
            try {
              const recent2 = await chat.fetchMessages({ limit: 20 });
              const found = recent2.find(m => m.id && m.id._serialized === sentId);
              if (found) {
                console.error(`poll: found message id=${sentId} ack=${found.ack} iter=${i}`);
                if (found.ack && found.ack > 0) break;
              } else {
                console.error(`poll: message id=${sentId} not found iter=${i}`);
              }
            } catch (e) {
              console.error('poll fetch failed', String(e));
            }
            await new Promise(r => setTimeout(r, 2000));
          }
        } catch (e) {
          console.error('chat diagnostics failed', String(e));
        }
      }
    } catch (e) {
      console.error('sent msg logging failed', String(e));
      console.log(JSON.stringify({ ok: true, detail: 'Сообщение доставлено в WhatsApp' }));
    }
  } catch (err) {
    const msg = err.message || String(err);
    console.log(JSON.stringify({ ok: false, error: msg }));
    process.exit(1);
  } finally {
    try {
      await client.destroy();
    } catch (_) {
      /* ignore */
    }
  }
}

main().catch(err => {
  console.log(JSON.stringify({ ok: false, error: err.message || String(err) }));
  process.exit(1);
});

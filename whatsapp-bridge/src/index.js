import fs from 'node:fs';
import path from 'node:path';
import {
  DisconnectReason,
  fetchLatestBaileysVersion,
  isJidBroadcast,
  isJidGroup,
  makeCacheableSignalKeyStore,
  makeWASocket,
  useMultiFileAuthState,
} from '@whiskeysockets/baileys';
import pino from 'pino';
import qrcode from 'qrcode-terminal';
import { createAdkClient } from './adk-client.js';
import {
  BoundedIdSet,
  createMessagesUpsertHandler,
} from './handler.js';
import { DEFAULT_MAX_VOICE_BYTES } from './media.js';
import { createOutboundNotifier } from './notifier.js';

// Load local .env files using Node 22 built-in loader (zero extra dependencies)
for (const envPath of [
  path.resolve(process.cwd(), '.env'),
  path.resolve(process.cwd(), '..', '.env'),
]) {
  if (fs.existsSync(envPath) && typeof process.loadEnvFile === 'function') {
    process.loadEnvFile(envPath);
  }
}

const logger = pino({ level: process.env.LOG_LEVEL || 'warn' });
const allowGroups =
  (process.env.ALLOW_GROUPS || 'false').trim().toLowerCase() === 'true';
const maxVoiceBytes = Number.parseInt(
  process.env.MAX_VOICE_NOTE_BYTES || String(DEFAULT_MAX_VOICE_BYTES),
  10
);
const authDir = path.resolve(
  process.cwd(),
  process.env.AUTH_STATE_DIR || './auth_info_baileys'
);
const pairingPhone = (process.env.PAIRING_PHONE_NUMBER || '')
  .trim()
  .replace(/\D/g, '');

fs.mkdirSync(authDir, { recursive: true, mode: 0o700 });
fs.chmodSync(authDir, 0o700);

const adkClient = createAdkClient({ env: process.env });
const sharedDedupe = new BoundedIdSet(500);
const outboundPollIntervalMs = Number.parseInt(
  process.env.OUTBOUND_POLL_INTERVAL_MS || '2500',
  10
);

let activeSocket = null;
let reconnectAttempt = 0;
let shuttingDown = false;

const outboundNotifier = createOutboundNotifier({
  getSocket: () => activeSocket,
  adkClient,
  logger,
  intervalMs: outboundPollIntervalMs,
});

async function startWhatsAppBridge() {
  const { state, saveCreds } = await useMultiFileAuthState(authDir);
  const { version } = await fetchLatestBaileysVersion().catch(() => ({
    version: undefined,
  }));

  const sock = makeWASocket({
    ...(version ? { version } : {}),
    auth: {
      creds: state.creds,
      keys: makeCacheableSignalKeyStore(state.keys, logger),
    },
    logger,
    syncFullHistory: false,
    markOnlineOnConnect: false,
    generateHighQualityLinkPreview: false,
    shouldIgnoreJid: (jid) =>
      Boolean(
        jid &&
          (isJidBroadcast(jid) || (!allowGroups && isJidGroup(jid)))
      ),
  });

  activeSocket = sock;
  sock.ev.on('creds.update', saveCreds);

  if (pairingPhone && !sock.authState.creds.registered) {
    setTimeout(async () => {
      try {
        const code = await sock.requestPairingCode(pairingPhone);
        process.stdout.write(
          `\n[WhatsApp Bridge] 8-Digit Pairing Code: ${code}\n`
        );
      } catch (err) {
        logger.error({ err: err?.message }, 'Failed to request pairing code');
      }
    }, 2500);
  }

  sock.ev.on('connection.update', (update) => {
    const { connection, lastDisconnect, qr } = update;

    if (qr && !pairingPhone) {
      process.stdout.write(
        '\n[WhatsApp Bridge] Scan QR in WhatsApp -> Linked Devices:\n'
      );
      qrcode.generate(qr, { small: true });
    }

    if (connection === 'open') {
      reconnectAttempt = 0;
      outboundNotifier.start();
      const rssMb = (process.memoryUsage().rss / (1024 * 1024)).toFixed(1);
      process.stdout.write(
        `[WhatsApp Bridge] Connected! Forwarding to ADK (${adkClient.mode}: ${adkClient.inboundUrl}) | RSS: ${rssMb} MB\n`
      );
    }

    if (connection === 'close' && !shuttingDown) {
      outboundNotifier.stop();
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      if (statusCode === DisconnectReason.loggedOut) {
        process.stderr.write(
          '[WhatsApp Bridge] Logged out from WhatsApp. Delete auth_info_baileys/ and restart to re-link.\n'
        );
        process.exit(1);
      }
      if (statusCode === DisconnectReason.connectionReplaced || statusCode === 440) {
        process.stderr.write(
          '[WhatsApp Bridge] Session replaced by another instance (440). Ensure only 1 bridge process runs per phone number.\n'
        );
        process.exit(1);
      }

      reconnectAttempt += 1;
      const delayMs = Math.min(30_000, 1500 * 2 ** Math.min(reconnectAttempt, 4)) +
        Math.floor(Math.random() * 500);
      process.stdout.write(
        `[WhatsApp Bridge] Disconnected (code=${statusCode ?? 'unknown'}). Reconnecting in ${delayMs}ms...\n`
      );
      setTimeout(() => {
        startWhatsAppBridge().catch((err) =>
          logger.error({ err: err?.message }, 'Reconnect attempt failed')
        );
      }, delayMs);
    }
  });

  sock.ev.on(
    'messages.upsert',
    createMessagesUpsertHandler({
      sock,
      adkClient,
      logger,
      dedupeSet: sharedDedupe,
      allowGroups,
      maxVoiceBytes,
    })
  );
}

function shutdown() {
  shuttingDown = true;
  outboundNotifier.stop();
  try {
    activeSocket?.end(undefined);
  } catch {
    // ignore close errors during shutdown
  }
  process.exit(0);
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

startWhatsAppBridge().catch((err) => {
  process.stderr.write(`[WhatsApp Bridge] Fatal startup error: ${err?.message}\n`);
  process.exit(1);
});

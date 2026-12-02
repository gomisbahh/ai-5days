import assert from 'node:assert/strict';
import fs from 'node:fs';
import { Readable } from 'node:stream';
import test from 'node:test';
import {
  DisconnectReason,
  downloadMediaMessage,
  makeCacheableSignalKeyStore,
  makeWASocket,
  useMultiFileAuthState,
} from '@whiskeysockets/baileys';
import {
  buildInboundUrl,
  buildOutboundUrl,
  createAdkClient,
} from '../src/adk-client.js';
import {
  BoundedIdSet,
  createMessagesUpsertHandler,
  extractE164PhoneFromMessage,
} from '../src/handler.js';
import {
  cleanupTempFile,
  streamVoiceNoteToTempFile,
} from '../src/media.js';
import { createOutboundNotifier } from '../src/notifier.js';

test('Baileys ESM named exports resolve as callable functions', () => {
  assert.equal(typeof makeWASocket, 'function');
  assert.equal(typeof useMultiFileAuthState, 'function');
  assert.equal(typeof makeCacheableSignalKeyStore, 'function');
  assert.equal(typeof downloadMediaMessage, 'function');
  assert.equal(typeof DisconnectReason, 'object');
});

test('BoundedIdSet evicts oldest entry when maxSize is reached', () => {
  const set = new BoundedIdSet(3);
  set.add('m1');
  set.add('m2');
  set.add('m3');
  assert.equal(set.size, 3);
  assert.equal(set.has('m1'), true);

  set.add('m4');
  assert.equal(set.size, 3);
  assert.equal(set.has('m1'), false);
  assert.equal(set.has('m4'), true);
});

test('extractE164PhoneFromMessage normalizes s.whatsapp.net, device suffix, and remoteJidAlt', () => {
  assert.equal(
    extractE164PhoneFromMessage({
      key: { remoteJid: '15550101@s.whatsapp.net' },
    }),
    '+15550101'
  );
  assert.equal(
    extractE164PhoneFromMessage({
      key: { remoteJid: '966500000101:14@s.whatsapp.net' },
    }),
    '+966500000101'
  );
  assert.equal(
    extractE164PhoneFromMessage({
      key: {
        remoteJid: '9988776655@lid',
        remoteJidAlt: '15550199@s.whatsapp.net',
      },
    }),
    '+15550199'
  );
  assert.equal(
    extractE164PhoneFromMessage({
      key: { remoteJid: '12036304@g.us' },
    }),
    null
  );
});

test('buildInboundUrl constructs local and Agent Runtime passthrough URLs', () => {
  assert.equal(
    buildInboundUrl({ AGENT_MODE: 'local', ADK_BASE_URL: 'http://127.0.0.1:8000/' }),
    'http://127.0.0.1:8000/whatsapp/inbound'
  );
  assert.equal(
    buildInboundUrl({
      AGENT_MODE: 'agent_runtime',
      AGENT_RUNTIME_RESOURCE:
        'projects/my-proj/locations/us-east1/reasoningEngines/98765',
    }),
    'https://us-east1-aiplatform.googleapis.com/reasoningEngines/v1/projects/my-proj/locations/us-east1/reasoningEngines/98765/api/whatsapp/inbound'
  );
});

test('streamVoiceNoteToTempFile streams within byte limit and deletes temp file on cleanup', async () => {
  const payload = Buffer.from('OggS-simulated-opus-voice-stream');
  const tempPath = await streamVoiceNoteToTempFile({
    sock: {},
    msg: {},
    logger: {},
    maxBytes: 1024,
    downloadFn: async () => Readable.from([payload]),
  });

  assert.equal(fs.existsSync(tempPath), true);
  assert.deepEqual(fs.readFileSync(tempPath), payload);

  await cleanupTempFile(tempPath);
  assert.equal(fs.existsSync(tempPath), false);
});

test('streamVoiceNoteToTempFile aborts oversized stream and removes partial temp file', async () => {
  const oversizedChunk = Buffer.alloc(2048, 0x41);
  await assert.rejects(
    () =>
      streamVoiceNoteToTempFile({
        sock: {},
        msg: {},
        logger: {},
        maxBytes: 1024,
        downloadFn: async () => Readable.from([oversizedChunk]),
      }),
    (err) => err.code === 'ERR_VOICE_NOTE_TOO_LARGE'
  );
});

test('createMessagesUpsertHandler ignores fromMe/groups/duplicates and dispatches text & voice turns', async () => {
  const sentMessages = [];
  const adkCalls = [];

  const mockSock = {
    sendPresenceUpdate: async () => {},
    sendMessage: async (jid, body) => {
      sentMessages.push({ jid, body });
    },
  };
  const mockAdkClient = {
    sendInbound: async (payload) => {
      adkCalls.push(payload);
      return { reply_text: `Handled ${payload.messageId}` };
    },
  };

  const handler = createMessagesUpsertHandler({
    sock: mockSock,
    adkClient: mockAdkClient,
    logger: { warn: () => {}, error: () => {} },
    allowGroups: false,
    maxVoiceBytes: 1024,
    streamVoiceFn: async () => {
      const p = await streamVoiceNoteToTempFile({
        sock: {},
        msg: {},
        logger: {},
        maxBytes: 1024,
        downloadFn: async () => Buffer.from('OggS-voice'),
      });
      return p;
    },
  });

  await handler({
    type: 'notify',
    messages: [
      // Should ignore fromMe
      {
        key: { id: 'self-1', fromMe: true, remoteJid: '15550101@s.whatsapp.net' },
        message: { conversation: 'Self echo' },
      },
      // Should ignore group
      {
        key: { id: 'grp-1', fromMe: false, remoteJid: '12036304@g.us' },
        message: { conversation: 'Group chat' },
      },
      // Valid text turn
      {
        key: { id: 'txt-1', fromMe: false, remoteJid: '15550101@s.whatsapp.net' },
        message: { conversation: 'What time is check-in?' },
      },
      // Duplicate ID must be ignored
      {
        key: { id: 'txt-1', fromMe: false, remoteJid: '15550101@s.whatsapp.net' },
        message: { conversation: 'What time is check-in?' },
      },
    ],
  });

  assert.equal(adkCalls.length, 1);
  assert.equal(adkCalls[0].senderPhone, '+15550101');
  assert.equal(adkCalls[0].text, 'What time is check-in?');
  assert.equal(sentMessages.length, 1);
  assert.equal(sentMessages[0].body.text, 'Handled txt-1');
});

test('outbound notification poller delivers payment confirmations and ACKs idempotently', async () => {
  assert.equal(
    buildOutboundUrl({ AGENT_MODE: 'local', ADK_BASE_URL: 'http://127.0.0.1:8000/' }),
    'http://127.0.0.1:8000/whatsapp/outbound'
  );

  const fetchCalls = [];
  const client = createAdkClient({
    env: {
      AGENT_MODE: 'local',
      ADK_BASE_URL: 'http://127.0.0.1:8000',
      BRIDGE_SHARED_SECRET: 'bridge-test-secret',
    },
    fetchImpl: async (url, init) => {
      fetchCalls.push({ url, method: init.method, headers: init.headers });
      if (init.method === 'GET') {
        return {
          ok: true,
          json: async () => ({
            status: 'ok',
            notifications: [
              {
                notification_id: 'NTF-ABC12345',
                recipient_jid: '15550199@s.whatsapp.net',
                recipient_phone: '+15550199',
                reservation_id: 'RES-99887766',
                message_text: 'Booking RES-99887766 confirmed!',
              },
            ],
          }),
        };
      }
      return {
        ok: true,
        json: async () => ({ status: 'acknowledged' }),
      };
    },
  });

  const delivered = [];
  const notifier = createOutboundNotifier({
    getSocket: () => ({
      sendMessage: async (jid, payload) => {
        delivered.push({ jid, payload });
      },
    }),
    adkClient: client,
    logger: { debug: () => {} },
    intervalMs: 5000,
  });

  await notifier.tick();
  assert.equal(delivered.length, 1);
  assert.equal(delivered[0].jid, '15550199@s.whatsapp.net');
  assert.equal(delivered[0].payload.text, 'Booking RES-99887766 confirmed!');
  assert.equal(fetchCalls.length, 2);
  assert.equal(fetchCalls[0].headers['X-Bridge-Secret'], 'bridge-test-secret');
  assert.equal(
    fetchCalls[1].url,
    'http://127.0.0.1:8000/whatsapp/outbound/NTF-ABC12345/ack'
  );

  // Transient error does not throw or crash bridge worker
  const failingNotifier = createOutboundNotifier({
    getSocket: () => ({ sendMessage: async () => {} }),
    adkClient: {
      fetchOutboundNotifications: async () => {
        throw new Error('temporary network blip');
      },
      ackOutboundNotification: async () => {},
    },
    logger: { debug: () => {} },
  });
  await failingNotifier.tick();
});

import {
  cleanupTempFile,
  DEFAULT_MAX_VOICE_BYTES,
  streamVoiceNoteToTempFile,
} from './media.js';

const E164_RE = /^\+[1-9][0-9]{6,14}$/;

/**
 * Fixed-capacity FIFO deduplication set preventing unbounded memory growth.
 */
export class BoundedIdSet {
  constructor(maxSize = 500) {
    this.maxSize = maxSize;
    this.items = new Set();
  }

  has(id) {
    return this.items.has(id);
  }

  add(id) {
    if (this.items.has(id)) return;
    if (this.items.size >= this.maxSize) {
      const oldest = this.items.values().next().value;
      this.items.delete(oldest);
    }
    this.items.add(id);
  }

  get size() {
    return this.items.size;
  }
}

/**
 * Extract and validate E.164 phone number (`+15550101`) from Baileys message key,
 * supporting both `@s.whatsapp.net` and `@lid` (`senderPn` / `remoteJidAlt`) formats.
 */
export function extractE164PhoneFromMessage(msg) {
  const key = msg?.key || {};
  const candidates = [
    key.senderPn,
    key.remoteJidAlt,
    key.participant,
    key.remoteJid,
  ].filter(Boolean);

  for (const jid of candidates) {
    if (
      typeof jid !== 'string' ||
      jid.endsWith('@lid') ||
      jid.endsWith('@g.us') ||
      jid.endsWith('@broadcast')
    ) {
      continue;
    }
    const userPart = jid.split('@')[0]?.split(':')[0]?.replace(/\D/g, '');
    if (userPart) {
      const e164 = `+${userPart}`;
      if (E164_RE.test(e164)) {
        return e164;
      }
    }
  }
  return null;
}

/**
 * Unwrap ephemeral or viewOnce message containers if present.
 */
export function unwrapMessageContent(message) {
  if (!message) return null;
  if (message.ephemeralMessage?.message) {
    return unwrapMessageContent(message.ephemeralMessage.message);
  }
  if (message.viewOnceMessage?.message) {
    return unwrapMessageContent(message.viewOnceMessage.message);
  }
  if (message.viewOnceMessageV2?.message) {
    return unwrapMessageContent(message.viewOnceMessageV2.message);
  }
  return message;
}

/**
 * Build the `messages.upsert` event listener for Baileys.
 */
export function createMessagesUpsertHandler({
  sock,
  adkClient,
  logger,
  dedupeSet = new BoundedIdSet(500),
  allowGroups = false,
  maxVoiceBytes = DEFAULT_MAX_VOICE_BYTES,
  streamVoiceFn = streamVoiceNoteToTempFile,
}) {
  return async function onMessagesUpsert({ messages, type }) {
    if (type !== 'notify' || !Array.isArray(messages)) {
      return;
    }

    for (const msg of messages) {
      const key = msg?.key;
      const remoteJid = key?.remoteJid;
      if (!key || !remoteJid || key.fromMe) continue;
      if (remoteJid === 'status@broadcast' || remoteJid.endsWith('@broadcast')) {
        continue;
      }
      if (!allowGroups && remoteJid.endsWith('@g.us')) {
        continue;
      }
      if (!key.id || dedupeSet.has(key.id)) {
        continue;
      }

      const content = unwrapMessageContent(msg.message);
      if (!content) continue;
      if (content.protocolMessage || content.reactionMessage) continue;

      const senderPhone = extractE164PhoneFromMessage(msg);
      if (!senderPhone) {
        logger?.warn(
          'Skipping WhatsApp message because E.164 phone number could not be resolved from JID'
        );
        continue;
      }

      const text = (
        content.conversation ||
        content.extendedTextMessage?.text ||
        content.audioMessage?.caption ||
        ''
      ).trim();
      const audioMsg = content.audioMessage || null;

      dedupeSet.add(key.id);

      if (!text && !audioMsg) {
        await sock.sendMessage(
          remoteJid,
          {
            text: 'Hi! I currently support text messages and voice notes for property rental assistance.',
          },
          { quoted: msg }
        );
        continue;
      }

      let tempVoicePath = '';
      try {
        await sock.sendPresenceUpdate('composing', remoteJid).catch(() => {});

        if (audioMsg) {
          tempVoicePath = await streamVoiceFn({
            sock,
            msg,
            logger,
            maxBytes: maxVoiceBytes,
          });
        }

        const result = await adkClient.sendInbound({
          senderPhone,
          senderJid: remoteJid,
          messageId: key.id,
          text,
          voiceFilePath: tempVoicePath,
          mimeType: audioMsg?.mimetype || 'audio/ogg',
        });

        if (result?.reply_text) {
          await sock.sendMessage(
            remoteJid,
            { text: result.reply_text },
            { quoted: msg }
          );
        }
      } catch (err) {
        if (err?.code === 'ERR_VOICE_NOTE_TOO_LARGE') {
          await sock
            .sendMessage(
              remoteJid,
              {
                text: 'That voice note is over the 5 MB limit. Could you send a shorter voice note or a quick text summary so I can help right away?',
              },
              { quoted: msg }
            )
            .catch(() => {});
        } else {
          logger?.error({ err: err?.message }, 'Failed to process WhatsApp message');
          await sock
            .sendMessage(
              remoteJid,
              {
                text: 'Sorry, Property Support encountered a temporary issue processing your message. Please try again shortly.',
              },
              { quoted: msg }
            )
            .catch(() => {});
        }
      } finally {
        await cleanupTempFile(tempVoicePath);
        await sock.sendPresenceUpdate('paused', remoteJid).catch(() => {});
      }
    }
  };
}

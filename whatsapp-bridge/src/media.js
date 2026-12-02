import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { downloadMediaMessage } from '@whiskeysockets/baileys';

export const DEFAULT_MAX_VOICE_BYTES = 5 * 1024 * 1024; // 5,242,880 bytes (5 MB)

/**
 * Transform stream that aborts immediately if cumulative bytes exceed `maxBytes`.
 * Keeps RAM flat and prevents oversized WhatsApp media downloads.
 */
export function createByteLimitTransform(maxBytes = DEFAULT_MAX_VOICE_BYTES) {
  let seenBytes = 0;
  return new Transform({
    transform(chunk, _encoding, callback) {
      seenBytes += chunk.length;
      if (seenBytes > maxBytes) {
        const err = new Error(
          `Voice note exceeds maximum allowed size of ${maxBytes} bytes.`
        );
        err.code = 'ERR_VOICE_NOTE_TOO_LARGE';
        callback(err);
        return;
      }
      callback(null, chunk);
    },
  });
}

/**
 * Safely delete an ephemeral temporary audio file without throwing on missing files.
 */
export async function cleanupTempFile(filePath) {
  if (!filePath) return;
  const resolved = path.resolve(filePath);
  const tmpRoot = fs.realpathSync(os.tmpdir());
  const normalizedTmpPrefix = tmpRoot.endsWith(path.sep)
    ? tmpRoot
    : tmpRoot + path.sep;
  const realParent = fs.existsSync(path.dirname(resolved))
    ? fs.realpathSync(path.dirname(resolved)) + path.sep
    : '';
  if (!realParent.startsWith(normalizedTmpPrefix)) {
    return;
  }
  await fs.promises.unlink(resolved).catch(() => {});
}

/**
 * Stream-decrypt an incoming Baileys audioMessage to an OS temporary file.
 * Never buffers the entire decrypted media in Node V8 heap or base64 strings.
 */
export async function streamVoiceNoteToTempFile({
  sock,
  msg,
  logger,
  maxBytes = DEFAULT_MAX_VOICE_BYTES,
  downloadFn = downloadMediaMessage,
}) {
  const safeFileName = `wa-voice-${crypto.randomUUID()}.ogg`;
  const tempFilePath = path.join(os.tmpdir(), safeFileName);

  try {
    const mediaStream = await downloadFn(
      msg,
      'stream',
      {},
      {
        logger,
        reuploadRequest: sock?.updateMediaMessage,
      }
    );
    const writeStream = fs.createWriteStream(tempFilePath, { mode: 0o600 });
    await pipeline(
      mediaStream,
      createByteLimitTransform(maxBytes),
      writeStream
    );
    return tempFilePath;
  } catch (err) {
    await cleanupTempFile(tempFilePath);
    throw err;
  }
}

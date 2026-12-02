/**
 * Lightweight outbound WhatsApp notification poller (< 1 KB overhead)
 * delivering asynchronous agent messages such as payment-completed booking confirmations.
 */
export function createOutboundNotifier({
  getSocket,
  adkClient,
  logger,
  intervalMs = 2500,
}) {
  let timer = null;
  let inFlight = false;

  async function tick() {
    if (inFlight) return;
    const sock = typeof getSocket === 'function' ? getSocket() : null;
    if (!sock || typeof sock.sendMessage !== 'function') return;

    inFlight = true;
    try {
      const items = await adkClient.fetchOutboundNotifications(10);
      for (const item of items) {
        if (!item?.notification_id || !item?.recipient_jid || !item?.message_text) {
          continue;
        }
        await sock.sendMessage(item.recipient_jid, {
          text: item.message_text,
        });
        await adkClient.ackOutboundNotification(item.notification_id);
      }
    } catch (err) {
      logger?.debug?.(
        { err: err?.message },
        'Outbound notification poll skipped due to transient error'
      );
    } finally {
      inFlight = false;
    }
  }

  function start() {
    stop();
    const safeInterval = Math.max(500, Number(intervalMs) || 2500);
    timer = setInterval(() => {
      tick();
    }, safeInterval);
    timer.unref?.();
  }

  function stop() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  return { start, stop, tick };
}

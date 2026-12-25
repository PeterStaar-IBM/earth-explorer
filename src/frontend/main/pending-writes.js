// The session writes that are still on their way, also of windows that are closed already.
// Before the app stops the backend, it waits for them, for at most a given time (Astra's review, S6).
function createPendingWrites() {
  const pending = new Set();

  return {
    // Keeps the promise until it settles, and returns it.
    track(promise) {
      const settled = Promise.resolve(promise).catch(() => {});
      pending.add(settled);
      settled.finally(() => pending.delete(settled));
      return promise;
    },
    // Resolves when every write that is on its way now has settled, or after timeoutMs.
    // It answers whether all of them settled in time.
    settled(timeoutMs) {
      let timer;
      const late = new Promise((resolve) => {
        timer = setTimeout(() => resolve(false), timeoutMs);
      });
      const all = Promise.all([...pending]).then(() => true);
      return Promise.race([all, late]).finally(() => clearTimeout(timer));
    },
    get size() {
      return pending.size;
    },
  };
}

module.exports = { createPendingWrites };

(() => {
  'use strict';

  const seriesLifetime = 24 * 60 * 60 * 1000;

  function openDatabase() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('skinali-pict-import', 1);
      request.onupgradeneeded = () => {
        const store = request.result.createObjectStore('series');
        store.createIndex('expires', 'expires');
      };
      request.onblocked = () => reject(new Error('Хранилище серий занято.'));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  async function withStore(mode, operation) {
    const database = await openDatabase();
    try {
      return await new Promise((resolve, reject) => {
        const transaction = database.transaction('series', mode);
        const request = operation(transaction.objectStore('series'));
        transaction.oncomplete = () => resolve(request?.result);
        transaction.onabort = () => reject(transaction.error);
      });
    } finally {
      database.close();
    }
  }

  function forScope(scope) {
    const sessionKey = 'skinali-pict-import:' + scope;
    return {
      async restore() {
        const id = sessionStorage.getItem(sessionKey);
        // Очистка после закрытия вкладок, в которых серию не завершили явно.
        await withStore('readwrite', (store) => {
          const cursor = store.index('expires').openCursor(IDBKeyRange.upperBound(Date.now()));
          cursor.onsuccess = () => {
            if (cursor.result) {
              cursor.result.delete();
              cursor.result.continue();
            }
          };
        });
        if (!id) {
          return null;
        }
        return withStore('readonly', (store) => store.get(id));
      },
      async save(series) {
        const id = sessionStorage.getItem(sessionKey) || Array.from(
          crypto.getRandomValues(new Uint32Array(4)),
        ).join('-');
        sessionStorage.setItem(sessionKey, id);
        await withStore('readwrite', (store) => store.put({
          ...series, expires: Date.now() + seriesLifetime,
        }, id));
      },
      async clear() {
        const id = sessionStorage.getItem(sessionKey);
        sessionStorage.removeItem(sessionKey);
        if (id) {
          await withStore('readwrite', (store) => store.delete(id));
        }
      },
    };
  }

  window.pictImportSeries = {forScope};
})();

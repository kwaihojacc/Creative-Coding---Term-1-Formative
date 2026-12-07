(() => {
  const DB_NAME = 'ars-electronica-collage-session';
  const GALLERY_DB_NAME = 'ars-electronica-collage-gallery';
  const OBJECTS = 'objects';
  const COLLAGES = 'collages';
  let dbPromise;
  let galleryDbPromise;
  function open() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      // Open the current version without requesting an upgrade. Orbit stays open in its own tab.
      const request = indexedDB.open(DB_NAME);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(OBJECTS)) db.createObjectStore(OBJECTS, { keyPath: 'id' });
      };
      request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
      request.onerror = () => reject(request.error || new Error('Could not open the collage workspace.'));
    });
    return dbPromise;
  }
  function openGallery() {
    if (galleryDbPromise) return galleryDbPromise;
    galleryDbPromise = new Promise((resolve, reject) => {
      const request = indexedDB.open(GALLERY_DB_NAME, 1);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(COLLAGES)) db.createObjectStore(COLLAGES, { keyPath: 'id' });
      };
      request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
      request.onerror = () => reject(request.error || new Error('Could not open the collage gallery.'));
      request.onblocked = () => reject(new Error('Close any older collage page tabs, then reload this page.'));
    });
    return galleryDbPromise;
  }
  function requestResult(request) {
    return new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error('The collage workspace could not be saved.'));
    });
  }
  function transactionDone(tx) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error || new Error('The collage workspace could not be saved.'));
      tx.onabort = () => reject(tx.error || new Error('The collage workspace update was cancelled.'));
    });
  }
  async function add(blob, metadata = {}) {
    const db = await open();
    const piece = { id: crypto.randomUUID(), blob, x: 4, y: 4, w: 66, z: Date.now(), createdAt: Date.now(), ...metadata };
    await requestResult(db.transaction(OBJECTS, 'readwrite').objectStore(OBJECTS).put(piece));
    return piece;
  }
  async function list() {
    const db = await open();
    const pieces = await requestResult(db.transaction(OBJECTS, 'readonly').objectStore(OBJECTS).getAll());
    return pieces.sort((a, b) => a.z - b.z || a.createdAt - b.createdAt);
  }
  async function update(id, values) {
    const db = await open();
    const piece = await requestResult(db.transaction(OBJECTS, 'readonly').objectStore(OBJECTS).get(id));
    if (!piece) return;
    await requestResult(db.transaction(OBJECTS, 'readwrite').objectStore(OBJECTS).put({ ...piece, ...values }));
  }
  async function remove(id) {
    const db = await open();
    await requestResult(db.transaction(OBJECTS, 'readwrite').objectStore(OBJECTS).delete(id));
  }
  async function clear() {
    const db = await open();
    await requestResult(db.transaction(OBJECTS, 'readwrite').objectStore(OBJECTS).clear());
  }
  async function replaceObjects(pieces) {
    const db = await open();
    const tx = db.transaction(OBJECTS, 'readwrite');
    const store = tx.objectStore(OBJECTS);
    store.clear();
    for (const piece of pieces) store.put(piece);
    await transactionDone(tx);
  }
  async function saveCollage(collage, expectedSavedAt) {
    const db = await openGallery();
    const tx = db.transaction(COLLAGES, 'readwrite');
    const store = tx.objectStore(COLLAGES);
    if (expectedSavedAt === undefined) {
      store.put(collage);
    } else {
      const previous = await requestResult(store.get(collage.id));
      if (!previous || previous.savedAt !== expectedSavedAt) {
        throw new Error('This gallery entry changed. Reopen it or save your canvas as a copy.');
      }
      store.put({ ...previous, ...collage });
    }
    await transactionDone(tx);
    return collage;
  }
  async function listCollages() {
    const db = await openGallery();
    const collages = await requestResult(db.transaction(COLLAGES, 'readonly').objectStore(COLLAGES).getAll());
    return collages.sort((a, b) => b.savedAt - a.savedAt);
  }
  async function deleteCollage(id) {
    const db = await openGallery();
    await requestResult(db.transaction(COLLAGES, 'readwrite').objectStore(COLLAGES).delete(id));
  }
  window.CollageStore = { add, list, update, remove, clear, replaceObjects, saveCollage, listCollages, deleteCollage };
})();

import { useCallback } from "react";

const STORAGE_KEY = "navitrans-offline-queue";

const loadQueue = () => {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
  } catch {
    return [];
  }
};

const saveQueue = (queue) => {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(queue));
};

function useOfflineSync(api, onSuccess) {
  const enqueue = useCallback((item) => {
    const queue = loadQueue();
    queue.push({
      id: crypto.randomUUID(),
      session_id: item.session_id,
      message: item.message,
      created_at: new Date().toISOString()
    });
    saveQueue(queue);
  }, []);

  const flush = useCallback(async () => {
    const queue = loadQueue();
    if (!queue.length) return;

    const remaining = [];

    for (const item of queue) {
      try {
        await api.post("/issues/chat", { session_id: item.session_id, message: item.message });
        if (onSuccess) {
          onSuccess(item);
        }
      } catch {
        remaining.push(item);
      }
    }

    saveQueue(remaining);
  }, [api, onSuccess]);

  return { enqueue, flush };
}

export default useOfflineSync;

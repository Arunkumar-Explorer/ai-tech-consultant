(() => {
  const worker = new Worker("./worker.js");
  let counter = 0;
  const pending = new Map();
  window.browserAPI = (path, data) => new Promise((resolve, reject) => {
    const id = ++counter;
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, request: JSON.stringify([path, data]) });
  });
  worker.onmessage = ({ data: { id, error, value } }) => {
    const call = pending.get(id);
    pending.delete(id);
    if (error) call.reject(new Error(error));
    else call.resolve(value);
  };
  worker.onerror = () => {
    for (const call of pending.values()) call.reject(new Error("Browser runtime unavailable."));
    pending.clear();
  };
  document.addEventListener("click", async event => {
    const link = event.target.closest('a[href^="/scope/"]');
    if (!link) return;
    event.preventDefault();
    const text = await api(link.getAttribute("href"));
    const file = document.createElement("a");
    file.href = URL.createObjectURL(new Blob([text], {type:"text/markdown"}));
    file.download = "proposal-" + link.getAttribute("href").split("/")[2] + ".md";
    file.click();
    setTimeout(() => URL.revokeObjectURL(file.href), 5000);
  });
})();

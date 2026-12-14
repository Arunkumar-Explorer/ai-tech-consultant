const cdn = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
async function start() {
  importScripts(cdn + "pyodide.js");
  const archive = fetch("./consult.zip").then(r => {
    if (!r.ok) throw Error("Project archive unavailable");
    return r.arrayBuffer();
  });
  const py = await loadPyodide({ indexURL: cdn });
  await py.loadPackage(["sqlite3","ssl","fastapi","httpx"]);
  py.unpackArchive(await archive, "zip");
  py.runPython("from bridge import dispatch");
  return py;
}
let runtime;
let sequence = Promise.resolve();
self.onmessage = ({ data: { id, request } }) => {
  sequence = sequence.then(async () => {
    try {
      runtime ??= start();
      const py = await runtime;
      py.globals.set("payload_json", request);
      const response = await py.runPythonAsync("await dispatch(payload_json)");
      self.postMessage({ id, ...JSON.parse(response) });
    } catch (error) {
      console.error(error);
      self.postMessage({ id, error: "Python could not complete this action. Reload to try again." });
    }
  });
};

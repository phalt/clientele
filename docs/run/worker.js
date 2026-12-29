// Runs the code of one page in Pyodide, in a worker so that the page never freezes.

const HELPERS = `
import importlib, io, linecache, pathlib, re, sys, traceback
from clientele.cache import decorator
from pyodide.code import eval_code_async

# Without a buffer, so that print(token, end="") shows each token when it arrives
sys.stdout = io.TextIOWrapper(io.FileIO(1, "w", closefd=False), encoding="utf-8", write_through=True)

saved_files = []

def new_names():
    while saved_files:
        path = saved_files.pop()
        path.unlink()
        sys.modules.pop(path.stem, None)
    # The cache outlives the namespace, so an answer from an earlier run could replace a new request
    decorator._default_backend.clear()
    return {"__name__": "__main__"}

async def run_block(statements, is_console, filename, names):
    """Run one block, and show the values as the Python prompt does if it is a console. Return the error, or None."""
    try:
        # A block that starts with "# books.py" is that file too. Later blocks can import it.
        if match := re.match(r"# (\\w+\\.py)\\n", statements[0]):
            path = pathlib.Path(match[1])
            path.write_text(statements[0])
            saved_files.append(path)
            importlib.invalidate_caches()
        for source in statements:
            linecache.cache[filename] = (len(source), None, source.splitlines(keepends=True), filename)
            value = await eval_code_async(source, names, filename=filename)
            if is_console and value is not None:
                print(repr(value))
    except BaseException as error:
        # Show only the reader's lines, not Pyodide's and Clientele's
        report = traceback.TracebackException.from_exception(error)
        lines = [frame for frame in report.stack if frame.filename.startswith("example-")]
        report.stack = traceback.StackSummary.from_list(lines)
        return "".join(report.format(chain=False))
`;

async function fetchWheel({ url, sha256 }) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Could not download ${url}`);
  const data = await response.arrayBuffer();
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  const hex = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (hex !== sha256) throw new Error(`${url} is not the expected file`);
  return data;
}

async function start() {
  const { pyodide: indexURL, wheels } = await (await fetch(new URL("packages.json", import.meta.url))).json();
  const [python, shim, ...archives] = await Promise.all([
    import(`${indexURL}pyodide.mjs`).then(({ loadPyodide }) => loadPyodide({ indexURL })),
    fetch(new URL("browser_backend.py", import.meta.url)).then((response) => response.text()),
    ...wheels.map(fetchWheel),
  ]);
  for (const archive of archives) python.unpackArchive(archive, "wheel");
  python.FS.writeFile("/home/pyodide/browser_backend.py", shim);

  const decoder = new TextDecoder();
  const write = (bytes) => {
    postMessage({ output: decoder.decode(bytes, { stream: true }) });
    return bytes.length;
  };
  python.setStdout({ write });
  python.setStderr({ write });
  await python.runPythonAsync(HELPERS);
  await python.runPythonAsync("import browser_backend; browser_backend.install()");
  return python;
}

const ready = start();
ready.then(() => postMessage({ ready: true }), (error) => postMessage({ failed: error.message }));
let names;

onmessage = async ({ data }) => {
  const python = await ready;
  if (data.fresh || !names) names = python.globals.get("new_names")();
  const statements = python.toPy(data.statements);
  const error = await python.globals.get("run_block")(statements, data.isConsole, data.filename, names);
  postMessage({ done: true, error: error ?? null });
};

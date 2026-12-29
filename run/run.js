// Adds a Run button to the Python blocks of a page. See "Run the examples" in CONTRIBUTING.md.
//
// The blocks of a page share one namespace, as in a notebook. Run on a block gives the same result as
// running the page from the top to that block.

let worker = null;
let executed = []; // The sources that the worker ran, from the top of the page
const failed = new Set(); // The positions of those that raised
let finish = null; // Ends the block that runs now
let show = () => {};

function call(message) {
  return new Promise((resolve) => {
    finish = resolve;
    worker.postMessage(message);
  });
}

function startWorker() {
  executed = [];
  worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });
  return new Promise((resolve, reject) => {
    worker.onerror = (event) => reject(new Error(event.message || "The worker did not start"));
    worker.onmessage = ({ data }) => {
      if (data.ready) resolve();
      else if (data.failed) reject(new Error(data.failed));
      else if (data.output !== undefined) show(data.output);
      else if (data.done) finish(data.error);
    };
  });
}

function stopWorker() {
  worker?.terminate();
  worker = null;
  executed = [];
}

// A pycon block has prompts and results. Run what follows the prompts, one statement at a time.
function statements(code, isConsole) {
  if (!isConsole) return [code];
  const found = [];
  for (const line of code.split("\n")) {
    if (line.startsWith(">>>")) found.push(line.slice(4));
    else if (line.startsWith("...") && found.length) found.push(`${found.pop()}\n${line.slice(4)}`);
  }
  return found;
}

function button(label) {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.className = "run-button";
  return element;
}

function setup() {
  if (!document.querySelector("[data-run-examples]")) return;
  const page = [...document.querySelectorAll(".language-python.highlight, .language-pycon.highlight")]
    .filter((block) => !block.matches(".no-run, .no-browser"));
  if (!page.length || page[0].dataset.runnable) return;
  stopWorker();
  const blocks = page.map((block, index) => {
    const code = block.querySelector("code");
    const isConsole = block.matches(".language-pycon");
    block.dataset.runnable = "true";
    return { index, code, isConsole, block, source: () => code.textContent };
  });
  const all = [];

  for (const { index, code, isConsole, block } of blocks) {
    const run = button("Run");
    const stop = button("Stop");
    const status = document.createElement("span");
    const output = document.createElement("pre");
    const bar = document.createElement("div");
    stop.hidden = output.hidden = true;
    status.setAttribute("role", "status");
    output.setAttribute("aria-label", "Output");
    output.tabIndex = 0;
    bar.className = "run-bar";
    output.className = "run-output";
    bar.append(run, stop, status);
    block.after(bar, output);
    all.push(run);
    if (!isConsole) {
      code.contentEditable = "plaintext-only";
      code.spellcheck = false;
      code.setAttribute("aria-label", "Example code, editable");
    }

    let stopped = false;
    const start = async () => {
      if (run.disabled) return;
      stopped = false;
      all.forEach((other) => (other.disabled = true));
      stop.hidden = false;
      output.hidden = true;
      output.textContent = "";
      output.classList.remove("run-failed");
      const print = (text) => {
        output.hidden = false;
        output.append(text);
      };
      try {
        if (!worker) {
          status.textContent = "Starting Python. The first time takes a few seconds.";
          await startWorker();
        }
        const sources = blocks.slice(0, index + 1).map((item) => item.source());
        const canContinue = executed.length <= index && executed.every((source, i) => source === sources[i]);
        if (!canContinue) executed = [];
        for (let i = executed.length; i <= index; i++) {
          show = i === index ? print : () => {};
          status.textContent = i === index ? "Running" : "Running the earlier examples on this page";
          const error = await call({
            fresh: i === 0,
            filename: `example-${i + 1}.py`,
            isConsole: blocks[i].isConsole,
            statements: statements(sources[i], blocks[i].isConsole),
          });
          if (stopped) return;
          executed.push(sources[i]);
          if (error) failed.add(i);
          else failed.delete(i);
          if (error && i === index) {
            // An earlier example can fail on purpose, so mention it only if this one fails too
            const earlier = [...failed].filter((number) => number < index).map((number) => number + 1);
            output.classList.add("run-failed");
            print(error + (earlier.length ? `\nThese earlier examples also failed: ${earlier.join(", ")}\n` : ""));
            status.textContent = "Failed";
            return;
          }
        }
        status.textContent = output.hidden ? "Done. No output." : "Done";
      } catch (error) {
        if (stopped) return;
        stopWorker();
        output.classList.add("run-failed");
        print(`Python did not start: ${error.message}`);
        status.textContent = "Failed";
      } finally {
        all.forEach((other) => (other.disabled = false));
        stop.hidden = true;
      }
    };
    run.addEventListener("click", start);
    code.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        start();
      }
    });
    stop.addEventListener("click", () => {
      stopped = true;
      stopWorker();
      status.textContent = "Stopped";
      finish?.(null);
      all.forEach((other) => (other.disabled = false));
      stop.hidden = true;
    });
  }
}

setup();
// With instant navigation, a new page does not load this script again
window.document$?.subscribe(setup);
window.addEventListener("pagehide", stopWorker);

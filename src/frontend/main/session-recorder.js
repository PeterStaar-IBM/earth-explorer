// Writes every step of an answer to the session log, in the order in which it happened.

// Shows JSON as data instead of as one long text.
function parsed(text) {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function secondsSince(time) {
  return Math.round((Date.now() - time) / 100) / 10;
}

function createSessionRecorder(log) {
  let lastSystem = null;

  // A problem with the log must not stop the answer. The log keeps the order of the writes.
  function report(error) {
    console.error(`Could not save to the session log: ${error.message}`);
  }

  function write(entry, data) {
    log.write(entry, data).catch(report);
  }

  // The prompt and the tools are part of every request, but are only saved when they change.
  function isNewSystem(prompt, tools) {
    const system = JSON.stringify([prompt, tools]);
    const changed = system !== lastSystem;
    lastSystem = system;
    return changed;
  }

  // What happens before the first question, such as loading the model.
  function prepare(entry) {
    if (entry.type !== "system" || isNewSystem(entry.prompt, entry.tools)) {
      log.hold(entry).catch(report);
    }
  }

  function trace(entry) {
    if (entry.type === "model_request") {
      const { body, ...rest } = entry;
      const system = { prompt: body.messages[0].content, tools: body.tools ?? [] };
      if (isNewSystem(system.prompt, system.tools)) {
        write({ time: entry.time, type: "system", ...system });
      }
      write(rest, body);
    } else if (entry.gzip) {
      const { gzip, ...rest } = entry;
      write(rest, Buffer.from(gzip, "base64"));
    } else {
      write("body" in entry ? { ...entry, body: parsed(entry.body) } : entry);
    }
  }

  // agent: who answers. The end of the answer says it, for when the session is opened again.
  function startAnswer(model, agent) {
    const started = Date.now();
    const tools = new Map();
    // The thinking or text that is arriving.
    let part = null;
    let finished = false;

    function finishPart() {
      if (part) {
        write({ time: new Date(part.started).toISOString(), type: part.type, text: part.text, seconds: secondsSince(part.started) });
        part = null;
      }
    }

    function addText(type, text) {
      if (part?.type !== type) {
        finishPart();
        part = { type, text: "", started: Date.now() };
      }
      part.text += text;
    }

    function finishTool(id, result) {
      const tool = tools.get(id);
      tools.delete(id);
      write({ type: "tool_result", id, name: tool?.name, ...result, seconds: tool && secondsSince(tool.started) });
    }

    return {
      // Something that the window also shows.
      add(event) {
        if (finished) {
          return;
        }
        if (event.thinking) {
          addText("thinking", event.thinking);
        } else if (event.text) {
          addText("answer", event.text);
        } else if (event.tool) {
          finishPart();
          const { id, name, title, details } = event.tool;
          tools.set(id, { name, started: Date.now() });
          write({ type: "tool_call", id, name, title, details, arguments: parsed(event.tool.arguments) });
        } else if (event.tool_result) {
          const { id, ok, summary, content, shown } = event.tool_result;
          // shown: the model saw an image, such as a picture of a document. The log keeps only that it did.
          finishTool(id, { ok, summary, output: parsed(content), ...(shown ? { shown } : {}) });
        } else if (event.place) {
          const { display_name: name, lat, lon } = event.place;
          write({ type: "place", name, lat: Number(lat), lon: Number(lon) }, event.place);
        } else if (event.markers) {
          // The results themselves are in the assets.
          const { keep, assets, sets } = event.markers;
          write({ type: "markers", keep, assets, sets: sets.map(({ title, source, found }) => ({ title, source, found })) });
        } else if (event.chart) {
          // The chart belongs to the tool that is running. Its numbers are small, so the log keeps them.
          write({ type: "chart", id: [...tools.keys()].at(-1), title: event.chart.title, asset: event.chart.asset, chart: event.chart });
        } else if (event.circle) {
          write({ type: "circle", ...event.circle });
        } else if (event.shapes) {
          write({ type: "shapes", ...event.shapes });
        } else if (event.navigation) {
          // What was asked for. The window adds what became of it, with the same ID.
          const { id, ...destination } = event.navigation;
          write({ type: "navigation", id, destination });
        } else if (event.clear) {
          write({ type: "clear" });
        }
      },
      // Something behind the scenes, such as a request to a service.
      trace(entry) {
        if (!finished) {
          finishPart();
          trace(entry);
        }
      },
      // Saves what has arrived so far, so that something else can follow it.
      flush: finishPart,
      // turn: what the backend says of a whole answer: where it was made, and the tables and documents it used.
      finish(status, error, turn = {}) {
        if (finished) {
          return;
        }
        finishPart();
        for (const id of [...tools.keys()]) {
          finishTool(id, { ok: false, summary: "Stopped" });
        }
        finished = true;
        const { destination, references } = turn;
        write({ type: "finished", status, model: turn.model ?? model, agent: turn.agent ?? agent, destination, references, seconds: secondsSince(started), error });
      },
    };
  }

  return { prepare, trace, startAnswer };
}

module.exports = { createSessionRecorder };

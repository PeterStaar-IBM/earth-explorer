// Rebuilds a session from its log: what the model remembers, and what was on the map.

// How many earlier questions a model remembers, with their answers and tool results.
const MAX_TURNS = 10;
// Who answers when nobody was chosen, and in sessions from before there were agents.
const GENERAL_AGENT = "general";

// What Continue asks, after an answer stopped at the most steps with tools. With a question, when others came after it.
function continueText(question = null) {
  return question ? `Go on where you stopped with this question: ${question}` : "Go on where you stopped.";
}

// The agent that was chosen last in the session.
function restoreAgent(entries) {
  return entries.findLast(({ type, agent }) => type === "agent" && typeof agent === "string")?.agent ?? GENERAL_AGENT;
}

// Returns each question that was answered completely, with its answer, like in a running session. The entry finished
// says who answered, and where. Without it, as in older sessions, the next request only gets the question and the answer.
function restoreTurns(entries) {
  const turns = [];
  let question = null;
  let turn = null;
  let reply = null;
  for (const entry of entries) {
    if (entry.type === "user" && !entry.text.startsWith("/")) {
      question = { role: "user", content: entry.text };
    } else if (entry.type === "model_request") {
      if (entry.step === 1) {
        turn = question && [question];
      }
      reply = { role: "assistant", content: "" };
      turn?.push(reply);
    } else if (entry.type === "answer" && reply) {
      reply.content += entry.text;
    } else if (entry.type === "tool_call" && reply) {
      const args = typeof entry.arguments === "string" ? entry.arguments : JSON.stringify(entry.arguments);
      (reply.tool_calls ??= []).push({ id: entry.id, type: "function", function: { name: entry.name, arguments: args } });
    } else if (entry.type === "tool_result") {
      const content = typeof entry.output === "string" ? entry.output : JSON.stringify(entry.output ?? {});
      turn?.push({ role: "tool", tool_call_id: entry.id, content });
    } else if (entry.type === "finished") {
      if (turn && entry.status === "complete") {
        const [asked, ...messages] = turn;
        turns.push({
          agent: entry.agent ?? null, model: entry.model ?? null, destination: entry.destination ?? null, status: "complete",
          question: asked.content, answer: messages.findLast(({ role }) => role === "assistant")?.content ?? "",
          references: entry.references ?? [], messages,
        });
      }
      turn = null;
      reply = null;
    } else if (entry.type === "model" && entry.status === "complete" && question) {
      // From before every step was saved.
      const messages = [{ role: "assistant", content: entry.text }];
      turns.push({ agent: null, model: null, destination: null, status: "complete", question: question.content,
        answer: entry.text, references: [], messages });
    }
  }
  return turns.slice(-MAX_TURNS);
}

// What is drawn over the map, and stays when other results are shown.
const DRAWN = ["circle", "shapes"];
const EMPTY_MAP = { sets: [], place: null, circles: [], shapes: [], assets: [] };

// What is on the map after an event: the results, the highlighted place, the circles, the features of
// maps in documents, and the references of the
// tables whose results are shown (for the chat, screen-context.js).
function changedMap(map, { place, markers, circle, shapes }) {
  if (place) {
    return { ...map, place };
  }
  if (markers) {
    // Circles that were drawn before the results belong to them, unless the results have their own.
    const own = markers.circles ?? [];
    const assets = markers.assets ?? [];
    return {
      sets: markers.keep ? [...map.sets, ...markers.sets] : markers.sets,
      place: markers.place ?? null,
      shapes: map.shapes ?? [],
      circles: own.length && !markers.keep ? own : [...map.circles, ...own],
      assets: markers.keep ? [...(map.assets ?? []), ...assets] : assets,
    };
  }
  if (circle) {
    return { ...map, circles: circle.keep ? [...map.circles, circle] : [circle] };
  }
  if (shapes) {
    return { ...map, shapes: shapes.keep ? [...(map.shapes ?? []), shapes] : [shapes] };
  }
  return EMPTY_MAP;
}

// Loads what was on the map at the end. "load" gets an entry, and returns its data.
// "complete" is false if a dataset was deleted, and for older sessions that didn't save their results.
async function restoreMap(entries, load) {
  let needed = [];
  for (const entry of entries) {
    if (entry.type === "clear") {
      needed = [];
    } else if (entry.type === "markers" && !entry.keep) {
      needed = needed.filter(({ type }) => DRAWN.includes(type));
    }
    if (["markers", "place", ...DRAWN].includes(entry.type)) {
      needed.push(entry);
    }
  }
  let map = EMPTY_MAP;
  let complete = true;
  const last = needed.findLast(({ type }) => !DRAWN.includes(type));
  for (const entry of needed) {
    if (entry.type === "markers") {
      const markers = entry.data || entry.assets ? await load(entry).catch(() => null) : null;
      complete &&= Boolean(markers);
      if (markers) {
        map = changedMap(map, { markers: { ...markers, keep: entry.keep } });
      }
    } else if (entry.type === "circle") {
      map = changedMap(map, { circle: entry });
    } else if (entry.type === "shapes") {
      map = changedMap(map, { shapes: entry });
    } else if (entry === last) {
      // A later place or result replaces an earlier place, so only the last one is needed.
      const place = entry.data ? await load(entry)
        : { kind: "point", lat: entry.lat, lon: entry.lon, display_name: entry.name };
      map = changedMap(map, { place });
    }
  }
  return { map, complete };
}

if (typeof module !== "undefined") {
  module.exports = { MAX_TURNS, EMPTY_MAP, GENERAL_AGENT, changedMap, continueText, restoreAgent, restoreTurns, restoreMap };
}

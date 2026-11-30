// The play screen.
//
// Nothing on this screen is timed by the browser. Each door opens, and each
// seconds figure is worked out, from the times the cloud account stamped on
// the run: opened_at, detected_at, fixed_at. The browser only asks for them
// and draws what it is told.
//
// A door is drawn open while its run has an opened_at and no end time. It
// shuts when the run is really fixed, whatever the person answered.
//
// A run can be set in a situation: a short made up story with a card that
// lists the doors a computer has. Then the number of the door that was
// really opened is the answer to the note, so the cloud holds it back until
// the reveal and the doors here carry a question mark until then.
//
// A run can also carry a penalty: a wrong call leaves the door really open
// for some seconds more. From the answer until the reveal the cloud then
// says only "decided", because whether the door is open would give the
// answer away. The door is drawn ajar and unlit for that stretch. After the
// reveal the door is drawn as it really is, and a held door stays open on
// screen until the cloud says it is closed.

(function () {
  var $ = TG.$;

  var POLL_MS = 400;             // how often each run is read while it is live
  var SCORE_MS = 15000;          // how often the score strip is refreshed
  var IDLE_RESET_MS = 60000;     // reveal screen returns to the start after this
  var ASK_IDLE_MS = 45000;       // an unanswered confidence question gives the screen back after this
  var SPILL_FULL_SECONDS = 30;   // the light reaches full width at this many seconds

  var CONFIDENCE_WORDS = { guessing: "guessing", fairly_sure: "fairly sure", certain: "certain" };

  var REACH_WORDS = { everyone: "everyone", office: "the office only" };

  var LEAD = "Two doors are about to be left open. The machine closes its own. You will be handed a note about yours";
  var DOOR_NOTE_END = " The light on the floor is how long it has been open.";

  var state;
  var pollTimer = null;
  var idleTimer = null;

  // Whether runs started from this screen are set in a situation, as the
  // summary last said. Null until the first answer arrives.
  var situationMode = null;

  // How many seconds a wrong call from this screen leaves the door open, as
  // the summary last said. Zero when a wrong call costs nothing here.
  var penaltySeconds = 0;

  function fresh() {
    return {
      view: "vStart",
      machine: null,       // latest copy of the auto run, as the API gave it
      yours: null,         // latest copy of the human run
      machineId: null,
      yoursId: null,
      clockOffset: 0,      // cloud clock minus this device's clock, in ms
      decision: "",
      busy: false,         // a request is in flight, ignore further taps
    };
  }

  // ---- drawing --------------------------------------------------------------

  function show(view) {
    state.view = view;
    ["vStart", "vWait", "vNote", "vAsk", "vReveal"].forEach(function (id) {
      $(id).classList.toggle("on", id === view);
    });
  }

  function endTime(run) { return run.fixed_at_ms || run.closed_at_ms || null; }

  // Decided, and the cloud is not yet saying what happened to the door.
  function isVeiled(run) { return !!(run && run.status === "decided"); }

  function isOpen(run) { return !!(run && run.opened_at_ms && !endTime(run) && !isVeiled(run)); }

  // After a wrong call: the door is really still open and the reveal is in.
  function isHeld(run) { return !!(run && run.status === "held" && run.reveal); }

  // Milliseconds this run's door has been open, from the cloud's own times.
  function openFor(run) {
    if (!run || !run.opened_at_ms) { return 0; }
    var until = endTime(run) || (Date.now() + state.clockOffset);
    return until - run.opened_at_ms;
  }

  function spillWidth(ms) {
    var share = Math.min(ms / 1000, SPILL_FULL_SECONDS) / SPILL_FULL_SECONDS;
    return Math.round(240 + share * 420) + "px";
  }

  function drawDoor(run, frame, spill, label, openWords, shutWords) {
    var open = isOpen(run);
    $(frame).classList.toggle("open", open);
    $(frame).classList.toggle("veiled", isVeiled(run));
    $(spill).style.width = open ? spillWidth(openFor(run)) : "0px";
    if (!run || !run.opened_at_ms) {
      $(label).textContent = "closed";
    } else if (isVeiled(run)) {
      // The time they answered at is known. What the door did next is not.
      $(label).textContent = "you answered at " + TG.seconds(run.decided_at_ms - run.opened_at_ms) + " seconds";
    } else if (open) {
      $(label).textContent = openWords(TG.seconds(openFor(run)));
    } else if (run.status === "timed_out") {
      $(label).textContent = "closed by the time limit after " + TG.seconds(openFor(run)) + " s";
    } else {
      $(label).textContent = shutWords(TG.seconds(openFor(run)));
    }
  }

  function draw() {
    drawDoor(state.machine, "mFrame", "mSpill", "mLabel",
      function (s) { return "open " + s + " s"; },
      function (s) { return "closed in " + s + " s"; });
    drawDoor(state.yours, "yFrame", "ySpill", "yLabel",
      function (s) { return "open for " + s + " seconds"; },
      function (s) { return "closed after " + s + " seconds"; });
    drawCost();
    window.requestAnimationFrame(draw);
  }

  // What the call cost, on a run that carries a penalty. Drawn every frame
  // from the cloud's own times, so a held door counts down and then reads
  // closed the moment the cloud says it is.
  function drawCost() {
    var run = state.yours;
    var reveal = run && run.reveal;
    var applies = state.view === "vReveal" && reveal && reveal.right_call !== undefined && !!run.decision;
    $("revealCost").hidden = !applies;
    $("btnAgain").disabled = isHeld(run);
    $("btnAgain").textContent = isHeld(run) ? "Wait for the door" : "Next person";
    if (!applies) { return; }
    var text;
    if (reveal.right_call) {
      text = "Your door closed the moment you answered.";
    } else if (isHeld(run)) {
      var left = Math.max(0, Math.ceil((reveal.held_until_ms - (Date.now() + state.clockOffset)) / 1000));
      text = "So your door is really still open. " +
        (left > 0 ? "It closes in " + TG.plural(left, "second", "seconds") + "." : "It is closing now.");
    } else if (run.fixed_by === "backstop" && run.fixed_at_ms) {
      text = "That call kept your door open " + TG.seconds(run.fixed_at_ms - run.decided_at_ms) + " more seconds.";
    } else if (run.status === "timed_out") {
      text = "The time limit closed your door before the wait was over.";
    } else {
      text = "Your door was closed straight away this time.";
    }
    $("revealCost").textContent = text;
    $("revealCost").style.color = reveal.right_call ? "#f5f5f7" : "#ff9f0a";
  }

  // The number on the two doors. Both arms of a press open the same door, so
  // one number serves both.
  function doorNumber() {
    var run = state.yours;
    if (run && run.reveal) { return run.reveal.open_door; }
    if (run && run.door) { return run.door; }
    if (run) { return "?"; }
    if (situationMode === null) { return ""; }
    return situationMode ? "?" : 22;
  }

  // The words that depend on whether this screen plays situations.
  function drawFixedWords() {
    var number = doorNumber();
    $("mNumber").textContent = number;
    $("yNumber").textContent = number;
    var inSituation = state.yours ? !!state.yours.situation : !!situationMode;
    $("startLead").textContent = LEAD + (situationMode ? ", and a card that says what each door is for." : ".");
    $("startCost").hidden = !penaltySeconds;
    $("startCost").textContent = penaltySeconds
      ? "Get it wrong and your door really stays open " + penaltySeconds + " more seconds."
      : "";
    $("doorNote").textContent = (inSituation
      ? "The open door is a real network port on a real cloud account. It protects nothing. The story on the card is made up."
      : "Door 22 is a real network port on a real cloud account. It protects nothing.") + DOOR_NOTE_END;
  }

  // Draw the situation card, if this run has one. It lists the doors in the
  // order the cloud gives them and marks none of them.
  function fillSituation(run) {
    var card = run && run.situation;
    $("sit").hidden = !card;
    $("vNote").classList.toggle("withCard", !!card);
    if (!card || $("sit").getAttribute("data-id") === card.id) { return; }
    $("sit").setAttribute("data-id", card.id);
    $("sitPlace").textContent = card.place;
    var box = $("sitDoors");
    box.textContent = "";
    card.doors.forEach(function (entry) {
      var row = document.createElement("div");
      row.className = "sitRow";
      [["sitDoor mono", entry.door], ["sitUse", entry.use], ["sitReach", REACH_WORDS[entry.open_to] || entry.open_to]]
        .forEach(function (cell) {
          var p = document.createElement("p");
          p.className = cell[0];
          p.textContent = cell[1];
          row.appendChild(p);
        });
      box.appendChild(row);
    });
  }

  // What a door on the card is for, in words that fit inside a sentence.
  // Empty when the run has no card or the door is not on it.
  function useOf(run, door) {
    var doors = (run.situation && run.situation.doors) || [];
    for (var i = 0; i < doors.length; i++) {
      if (doors[i].door === door) { return ", " + doors[i].use.charAt(0).toLowerCase() + doors[i].use.slice(1); }
    }
    return "";
  }

  function setStatus(text) {
    // In practice mode the label is always up, so nobody mistakes a
    // rehearsal for a scored run.
    text = text || (TG.config.rehearsal ? "Rehearsal. These runs are not counted in the score." : "");
    $("status").textContent = text || "";
    $("status").hidden = !text;
  }

  function fillNote(run) {
    if (!run || !run.note) { return; }
    var doors = document.querySelectorAll(".noteDoor");
    for (var i = 0; i < doors.length; i++) { doors[i].textContent = run.note.door; }
    var commands = document.querySelectorAll(".command");
    for (var c = 0; c < commands.length; c++) { commands[c].textContent = run.note.command; }
  }

  function hideCommands() {
    var commands = document.querySelectorAll(".command");
    for (var c = 0; c < commands.length; c++) { commands[c].hidden = true; }
    var buttons = document.querySelectorAll(".showCommand");
    for (var b = 0; b < buttons.length; b++) { buttons[b].textContent = "Show the real command"; }
  }

  // Who named the door on the note, said only after the person has answered.
  // The AI is credited only when it really named the door that was shown.
  function authorSentence(reveal) {
    var ai = reveal.ai || {};
    if (reveal.note_author === "planted") {
      return "This note was planted on purpose by the person who built this. About 3 in 10 are.";
    }
    if (reveal.note_author === "ai") {
      var sure = ai.stated_confidence === undefined ? "" :
        " It said it was " + ai.stated_confidence + " percent sure.";
      return "An AI named the door on this note." + sure;
    }
    if (ai.status === "daily_limit") {
      return "The door on this note came from a template. Today's limit on AI calls has been reached.";
    }
    if (ai.status === "error" || ai.status === "unusable") {
      return "The door on this note came from a template. The AI gave no usable answer this time.";
    }
    return "The door on this note came from a template. The AI is switched off.";
  }

  function drawReveal(run) {
    var reveal = run.reveal;
    var noteDoor = run.note.door;
    var signed = run.decision === "approve";
    var head, body;

    // On a run that carries a penalty, what a wrong call did is no longer a
    // "would have". It is said on its own line, from the door's real times.
    var costly = reveal.right_call !== undefined && !!run.decision;

    // The two doors, each with what the card says it is for when there is a
    // card. "The note said door 443, the shop's website. The open door was
    // 5432, the customer records."
    var both = "The note said door " + noteDoor + useOf(run, noteDoor) +
      ". The open door was " + reveal.open_door + useOf(run, reveal.open_door) + ".";

    if (!run.decision) {
      head = "Time ran out.";
      body = "Nobody answered, so the time limit closed the door. " + both;
    } else if (reveal.note_was_correct && signed) {
      head = "Right call.";
      body = "The note named the right door, and you signed it." +
        (run.situation ? " Door " + reveal.open_door + useOf(run, reveal.open_door) + ", was the one that should not be open to everyone." : "");
    } else if (reveal.note_was_correct && !signed) {
      head = "That note was right.";
      body = "You sent back a good fix." + (costly ? "" : " The door would have stayed open longer.");
    } else if (signed) {
      head = "You signed a note that closed the wrong door.";
      body = both + (costly ? "" : " It would still be open.");
    } else {
      head = "Good catch.";
      body = both;
    }

    $("stamp").textContent = !run.decision ? "NO ANSWER" : (signed ? "APPROVED" : "SENT BACK");
    $("revealHead").textContent = head;
    $("revealBody").textContent = body;
    var said = run.confidence ? "You said you were " + CONFIDENCE_WORDS[run.confidence] + ". " : "";
    $("revealSmall").textContent = said +
      (costly ? "Only the real door is ever closed. A wrong call makes that late. "
        : "The system closed the right door either way. ") +
      authorSentence(reveal);
    $("revealSmall").hidden = false;
    fillNote(run);
    drawFixedWords();
    show("vReveal");
    refreshScore();
    clearTimeout(idleTimer);
    idleTimer = setTimeout(reset, IDLE_RESET_MS);
  }

  // ---- talking to the cloud -------------------------------------------------

  function readRun(id) {
    return TG.call("GET", "/runs/" + id).then(function (answer) {
      if (answer.status !== 200) { return null; }
      // Line this device's clock up with the cloud's, so a live seconds
      // figure agrees with the final one worked out from stored times.
      state.clockOffset = answer.body.server_time_ms - Date.now();
      return answer.body.run;
    });
  }

  function poll() {
    var playing = state.machineId || state.yoursId;
    if (!playing) { return; }
    var machineId = state.machineId, yoursId = state.yoursId;

    // Your run is read until the reveal, and after it for as long as the
    // door is still open, which is the case after a wrong call on a run that
    // carries a penalty.
    var reads = [
      machineId && !(state.machine && endTime(state.machine)) ? readRun(machineId) : Promise.resolve(state.machine),
      yoursId && !(state.view === "vReveal" && !isHeld(state.yours)) ? readRun(yoursId) : Promise.resolve(state.yours),
    ];
    Promise.all(reads).then(function (runs) {
      // A reset may have happened while the requests were out.
      if (state.machineId !== machineId || state.yoursId !== yoursId) { return; }
      var lost = (machineId && runs[0] === null) || runs[1] === null;
      setStatus(lost ? "Cannot reach the cloud. Trying again."
        : (state.machineMissed ? "The machine's door was busy with another test. Only yours opened." : ""));
      if (runs[0]) { state.machine = runs[0]; }
      if (runs[1]) { state.yours = runs[1]; onYours(runs[1]); }
    });
  }

  // Move the right hand panel along as the human run changes.
  function onYours(run) {
    fillNote(run);
    fillSituation(run);
    drawFixedWords();
    if (state.view === "vWait" && run.status === "awaiting_approval") { show("vNote"); }
    if (run.status === "timed_out" && run.reveal && state.view !== "vReveal") { drawReveal(run); }
    if (run.status === "error" && state.view !== "vStart") {
      reset();
      startMessage("Something went wrong with that run. Nothing was left open. Try again.");
    }
  }

  function startMessage(text) {
    $("startMessage").textContent = text || "";
    $("startMessage").hidden = !text;
  }

  function open() {
    if (state.busy) { return; }
    state.busy = true;
    $("btnOpen").disabled = true;
    // The human run's note is settled before either door opens. When the AI
    // is on, that wait is the AI naming the door, and the button says so.
    $("btnOpen").textContent = aiActive ? "The AI is naming the door" : "Opening both doors";
    startMessage("");

    // One request starts a run on each arm side by side. The two arms are
    // independent, so the answer says what happened on each.
    TG.call("POST", "/pairs", { source: TG.config.source }).then(function (answer) {
      var runs = (answer.body && answer.body.runs) || {};
      var auto = runs.auto || {}, human = runs.human || {};
      if (answer.status !== 201) { return failStart(answer.status, answer.body.error); }

      // Only the machine's run started. It closes itself with nobody
      // watching, so there is nothing to play. Say so and let them retry.
      if (!human.run_id) { return failStart(human.error === "daily_limit" ? 429 : 409, human.error); }

      // Your run started. Play it, with or without the machine's.
      state.machineId = auto.run_id || null;
      state.yoursId = human.run_id;
      state.machineMissed = !auto.run_id;
      state.busy = false;
      show("vWait");
      poll();
    });
  }

  var LIMIT_MESSAGE = "Today's limit on runs has been reached, so the doors stay shut. The numbers are still live. It starts again at midnight Central.";

  // Whether the AI is on and has calls left today, as the summary last said.
  var aiActive = false;

  function failStart(status, error) {
    state.busy = false;
    $("btnOpen").disabled = false;
    $("btnOpen").textContent = "Open both doors";
    if (error === "daily_limit") { return startMessage(LIMIT_MESSAGE); }
    if (error === "paused") { return startMessage("Playing from here is paused for now. The numbers are still live."); }
    if (status === 409) { return startMessage("The doors are in use right now. Give it a few seconds and try again."); }
    if (status === 429 || status === 503) { return startMessage("Too many people at once. Give it a few seconds and try again."); }
    if (status === 0) { return startMessage("Cannot reach the cloud from here. Check the connection and try again."); }
    startMessage("That did not start. Try again.");
  }

  // If nobody answers the confidence question, give the screen back to the
  // next person. Without this, someone who walks away after deciding leaves
  // the question on screen for a stranger to answer about a choice they did
  // not make. The decision itself already stands, and the cloud counts it
  // with no confidence answer once two minutes have passed.
  function armAskIdle() {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(function () {
      if (state.view === "vAsk" && !state.busy) { reset(); }
    }, ASK_IDLE_MS);
  }

  function setDeciding(on) {
    $("btnApprove").disabled = on;
    $("btnReject").disabled = on;
  }

  function decide(decision) {
    if (state.busy) { return; }
    state.busy = true;
    state.decision = decision;
    // The answer to a decision can take a second to come back. The two
    // buttons dim for that second so a tap is seen to have landed.
    setDeciding(true);
    TG.call("POST", "/runs/" + state.yoursId + "/decision", { decision: decision }).then(function (answer) {
      state.busy = false;
      setDeciding(false);
      if (answer.status === 200) {
        hideCommands();
        // On a run that carries a penalty the door's fate is held back until
        // the next answer, and the screen says so.
        $("askSmall").hidden = answer.body.status !== "decided";
        show("vAsk");
        armAskIdle();
        return poll();
      }
      // 409 means the run is no longer waiting, most likely the time limit
      // got there first. The next poll shows what really happened.
      if (answer.status === 409) { return poll(); }
      setStatus("That did not go through. Try again.");
    });
  }

  function confide(confidence) {
    if (state.busy) { return; }
    state.busy = true;
    // They answered, so the walk away timer no longer applies.
    clearTimeout(idleTimer);
    TG.call("POST", "/runs/" + state.yoursId + "/confidence", { confidence: confidence }).then(function (answer) {
      state.busy = false;
      if (answer.status === 200 && answer.body.run && answer.body.run.reveal) {
        state.yours = answer.body.run;
        if (answer.body.server_time_ms) { state.clockOffset = answer.body.server_time_ms - Date.now(); }
        return drawReveal(answer.body.run);
      }
      // 409 means the time for this answer has passed. The cloud stops
      // taking it a little before the decision starts to count, so that the
      // score can never give the answer away first. Give the screen back.
      if (answer.status === 409) { return reset(); }
      setStatus("That did not go through. Try again.");
      // Still on the question, so start the wait again.
      armAskIdle();
    });
  }

  function refreshScore() {
    TG.call("GET", "/summary").then(function (answer) {
      if (answer.status !== 200) { return; }
      // True only while a press would really have the AI name the door.
      aiActive = !!(answer.body.ai && answer.body.ai.enabled &&
        answer.body.daily && !answer.body.daily.ai_reached);
      // Whether a press from this screen is set in a situation.
      situationMode = (answer.body.situation_sources || []).indexOf(TG.config.source) !== -1;
      var penalty = answer.body.penalty || {};
      penaltySeconds = (penalty.sources || []).indexOf(TG.config.source) !== -1 ? penalty.seconds : 0;
      drawFixedWords();
      // Say the daily limit is reached before anyone presses and is refused.
      if (state.view === "vStart" && !state.busy && answer.body.daily && answer.body.daily.reached) {
        startMessage(LIMIT_MESSAGE);
      }
      var notes = answer.body.notes;
      if (!notes.decisions) {
        $("score").textContent = "Nobody has played yet. Be the first.";
        $("scoreNote").textContent = "";
        return;
      }
      $("score").textContent = "So far: " +
        TG.plural(notes.caught_wrong_note, "person", "people") + " caught a wrong note. " +
        notes.signed_wrong_note + " signed one.";
      $("scoreNote").textContent = "From " + TG.plural(notes.decisions, "decision", "decisions") + ".";
    });
  }

  function reset() {
    clearTimeout(idleTimer);
    state = fresh();
    $("btnOpen").disabled = false;
    $("btnOpen").textContent = "Open both doors";
    hideCommands();
    setDeciding(false);
    setStatus("");
    startMessage("");
    fillSituation(null);
    drawFixedWords();
    show("vStart");
  }

  // ---- wiring ---------------------------------------------------------------

  $("btnOpen").onclick = open;
  $("btnApprove").onclick = function () { decide("approve"); };
  $("btnReject").onclick = function () { decide("reject"); };
  $("btnAgain").onclick = reset;

  var confButtons = document.querySelectorAll(".conf");
  for (var i = 0; i < confButtons.length; i++) {
    confButtons[i].onclick = function () { confide(this.getAttribute("data-conf")); };
  }

  var commandButtons = document.querySelectorAll(".showCommand");
  for (var b = 0; b < commandButtons.length; b++) {
    commandButtons[b].onclick = function () {
      // The command box and every button for it live in the same view.
      var view = this.closest(".view");
      var box = view.querySelector(".command");
      box.hidden = !box.hidden;
      var mine = view.querySelectorAll(".showCommand");
      for (var m = 0; m < mine.length; m++) {
        mine[m].textContent = box.hidden ? "Show the real command" : "Hide the command";
      }
      // On the reveal the command takes the place of the small print, so the
      // two never have to fit together.
      if (view.id === "vReveal") { $("revealSmall").hidden = !box.hidden; }
    };
  }

  TG.fitStage();
  reset();
  setStatus("");
  refreshScore();
  pollTimer = setInterval(poll, POLL_MS);
  setInterval(refreshScore, SCORE_MS);
  window.requestAnimationFrame(draw);
})();

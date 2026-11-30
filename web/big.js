// The big screen. Nobody touches it. It reads the summary every few seconds
// and redraws.
//
// Every figure here comes from GET /summary, which works it out from the
// table when asked. A part with no data yet says so in words. It never shows
// a zero dressed up as a result.
//
// If the cloud cannot be reached, the screen keeps showing the last numbers
// it received and says when they were saved.

(function () {
  var $ = TG.$;

  var REFRESH_MS = 5000;
  var SAVED_KEY = "trust-gap-summary";

  // The dot plot runs on a log scale from 2 to 60 seconds, so a 4 second
  // machine run and a 30 second human run both fit and stay apart.
  var SCALE_MIN = 2, SCALE_MAX = 60;
  var ROWS = [14, 26, 38, 50, 62, 74, 86];
  var TICKS = [2, 5, 10, 30, 60];

  var LEVELS = [
    ["guessing", "People who were guessing"],
    ["fairly_sure", "People who were fairly sure"],
    ["certain", "People who were certain"],
  ];

  function position(seconds) {
    var clamped = Math.min(Math.max(seconds, SCALE_MIN), SCALE_MAX);
    return (Math.log(clamped / SCALE_MIN) / Math.log(SCALE_MAX / SCALE_MIN) * 100).toFixed(1) + "%";
  }

  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }

  function drawTypical(prefix, spread) {
    var has = spread.count > 0;
    $(prefix + "Median").textContent = has ? spread.median.toFixed(1) : "no runs yet";
    $(prefix + "Median").style.fontSize = has ? "" : "44px";
    $(prefix + "Unit").hidden = !has;
    $(prefix + "Count").textContent = has
      ? "middle value of " + TG.plural(spread.count, "run", "runs") +
        ", from " + spread.fastest.toFixed(1) + " to " + spread.slowest.toFixed(1) + " seconds"
      : "";
  }

  // The plot holds the newest runs, up to a limit set by the API. While
  // every finished run fits, the heading says so. Once some are left out, it
  // says how many are shown, so the heading never claims more than the plot.
  function drawPlotTitle(shown, finished) {
    $("plotTitle").textContent = shown < finished
      ? "The newest " + shown + " runs"
      : "Every run so far";
  }

  function drawDots(recent) {
    var plot = $("plot");
    plot.textContent = "";
    // Oldest first, so each run keeps its row as newer ones arrive.
    recent.slice().reverse().forEach(function (run, index) {
      var dot = element("span", "dot");
      var machine = run.arm === "auto";
      var color = machine ? "#2997ff" : "#ff9f0a";
      dot.style.left = position(run.seconds_exposed);
      dot.style.top = ROWS[(machine ? index : index * 3 + 1) % ROWS.length] + "%";
      dot.style.border = "3px solid " + color;
      dot.style.background = run.signed_wrong_note ? "#161617" : color;
      plot.appendChild(dot);
    });
    $("plotNote").textContent = recent.length
      ? "Seconds the door stayed open. Further right is longer. " + TG.plural(recent.length, "run", "runs") + " shown."
      : "No finished runs yet.";
  }

  // What wrong calls have cost in real seconds, once any have. A wrong call
  // on the expo screen leaves the door open for a while, and that time is in
  // the figures above. This line says how much of it there has been.
  function drawWrongCalls(cost) {
    if (!cost || !cost.doors_held_open) { return; }
    $("plotNote").textContent += " Wrong calls have kept " +
      TG.plural(cost.doors_held_open, "door", "doors") + " open " +
      cost.extra_seconds.toFixed(0) + " more seconds in all.";
  }

  function drawTicks() {
    var box = $("ticks");
    TICKS.forEach(function (seconds, index) {
      var tick = element("p", "tick mono", seconds + " s");
      tick.style.left = position(seconds);
      tick.style.transform = index === 0 ? "translateX(0)" :
        (index === TICKS.length - 1 ? "translateX(-100%)" : "translateX(-50%)");
      box.appendChild(tick);
    });
  }

  // One labelled bar: a name, "right of total", and the share filled in.
  function levelRow(label, right, total, color) {
    var wrap = element("div");
    wrap.style.cssText = "display:flex; flex-direction:column; gap:6px";
    var head = element("div");
    head.style.cssText = "display:flex; justify-content:space-between; gap:12px";
    var name = element("p", "", label);
    name.style.cssText = "font-size:18px; font-weight:600";
    var count = element("p", "mono muted", total ? right + " of " + total : "none yet");
    count.style.cssText = "font-size:17px; white-space:nowrap";
    head.appendChild(name);
    head.appendChild(count);
    var bar = element("div", "bar");
    var fill = element("div");
    fill.style.width = total ? Math.round(right / total * 100) + "%" : "0%";
    if (color) { fill.style.background = color; }
    bar.appendChild(fill);
    wrap.appendChild(head);
    wrap.appendChild(bar);
    return wrap;
  }

  // The AI's answers, grouped by how sure it said it was, in its own words.
  // Live notes are used once there are any. Until then, the scored test
  // cases. The two are never mixed, and the note under the bars says which.
  // Nothing is drawn until the AI has really answered something.
  function aiSource(ai) {
    if (!ai) { return null; }
    if (ai.live && ai.live.answers) { return { tally: ai.live, words: "live notes" }; }
    if (ai.cases && ai.cases.answers) { return { tally: ai.cases, words: "test cases" }; }
    return null;
  }

  // Two bars at most. The first is the figure the AI gave most often. The
  // second is every other figure it gave, added together, so that no one
  // figure is picked out over another when several are tied.
  function aiRows(groups) {
    if (!groups.length) { return []; }
    var rows = [["The AI, " + groups[0].stated + " percent sure", groups[0].right, groups[0].answers]];
    var rest = groups.slice(1);
    if (rest.length === 1) {
      rows.push(["The AI, " + rest[0].stated + " percent sure", rest[0].right, rest[0].answers]);
    } else if (rest.length > 1) {
      var right = 0, answers = 0;
      rest.forEach(function (group) { right += group.right; answers += group.answers; });
      rows.push(["The AI, any other figure", right, answers]);
    }
    return rows;
  }

  function drawConfidence(notes, confidence, ai) {
    $("score").textContent = notes.shown_wrong_note
      ? TG.plural(notes.caught_wrong_note, "person", "people") + " caught a wrong note. " +
        notes.signed_wrong_note + " signed one."
      : "Nobody has been shown a wrong note yet.";

    var box = $("levels");
    box.textContent = "";
    var answered = 0;
    LEVELS.forEach(function (level) {
      var tally = confidence[level[0]];
      answered += tally.calls;
      box.appendChild(levelRow(level[1], tally.right, tally.calls));
    });

    var source = aiSource(ai);
    var aiNote = "";
    if (source) {
      var groups = source.tally.by_stated_confidence;
      var gaveFigure = 0;
      groups.forEach(function (group) { gaveFigure += group.answers; });
      aiRows(groups).forEach(function (row) {
        box.appendChild(levelRow(row[0], row[1], row[2], "#2997ff"));
      });
      // The bars only hold answers that came with a figure. If some did not,
      // say how many did, so the bars and the total can be squared.
      aiNote = " Blue: the AI named the right door on " + source.tally.named_the_right_door +
        " of " + source.tally.answers + " " + source.words +
        (gaveFigure < source.tally.answers ? ", and said how sure it was on " + gaveFigure : "") + ".";
    }

    var peopleNote = answered
      ? "Each bar is the share of right calls at that level of confidence. If people knew what they knew, the bars would climb."
      : "Each bar will show the share of right calls at that level of confidence, once people have played.";
    // With the AI's bars in the card there is less room, so say it shorter.
    if (source) { peopleNote = "Each bar is the share of right calls at that level of confidence."; }
    $("levelsNote").textContent = peopleNote + aiNote;
  }

  function drawLastRun(lastAt, generatedAt, daily, aiEnabled) {
    // When the day's ceiling on public runs is reached, that is the line
    // that matters: it explains why the doors on the other screen stay shut.
    if (daily && daily.reached) {
      $("lastRun").textContent = "Today's limit of " + daily.public_run_limit +
        " runs has been reached. The automatic test still runs every hour.";
      return;
    }
    if (daily && daily.ai_reached && aiEnabled) {
      $("lastRun").textContent = "Today's limit of " + daily.ai_call_limit +
        " AI calls has been reached. The door on each note now comes from a template.";
      return;
    }
    if (!lastAt) { $("lastRun").textContent = "The automatic test runs every hour."; return; }
    var minutes = Math.max(0, Math.round((new Date(generatedAt) - new Date(lastAt)) / 60000));
    var next = 60 - (minutes % 60);
    $("lastRun").textContent = "Last automatic test: " + TG.plural(minutes, "minute", "minutes") +
      " ago. The next one is due in about " + TG.plural(next, "minute", "minutes") + ".";
  }

  function draw(summary) {
    drawTypical("auto", summary.tally.auto.seconds_exposed);
    drawTypical("human", summary.tally.human.seconds_exposed);
    drawDots(summary.recent);
    drawWrongCalls(summary.wrong_calls);
    drawPlotTitle(summary.recent.length, summary.tally.auto.fixed + summary.tally.human.fixed);
    drawConfidence(summary.notes, summary.confidence, summary.ai);
    drawLastRun(summary.last_scheduled_run_at, summary.generated_at, summary.daily,
      !!(summary.ai && summary.ai.enabled));
  }

  function clockTime(iso) {
    return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function refresh() {
    TG.call("GET", "/summary").then(function (answer) {
      if (answer.status === 200) {
        try { localStorage.setItem(SAVED_KEY, JSON.stringify(answer.body)); } catch (error) { /* storage is optional */ }
        $("status").hidden = true;
        return draw(answer.body);
      }
      var saved = null;
      try { saved = JSON.parse(localStorage.getItem(SAVED_KEY)); } catch (error) { saved = null; }
      $("status").hidden = false;
      if (saved) {
        $("status").textContent = "Cannot reach the cloud. Showing numbers saved at " + clockTime(saved.generated_at) + ".";
        draw(saved);
      } else {
        $("status").textContent = "Cannot reach the cloud, and no saved numbers yet.";
      }
    });
  }

  TG.fitStage();
  $("repo").textContent = TG.config.repo;
  drawTicks();
  refresh();
  setInterval(refresh, REFRESH_MS);
})();

// Where the screens find the live system. Change these two lines to point
// the same pages at a different deployment.
window.TRUST_GAP = {
  api: "https://iey4mby80b.execute-api.us-east-1.amazonaws.com",
  // Stored on each run so expo plays can be told apart from site plays.
  source: "expo",
};

// Practice mode. Open play.html?rehearsal and every run is filed as a
// rehearsal: real, stored, and left out of every figure the screens show.
if (/[?&]rehearsal\b/.test(window.location.search)) {
  window.TRUST_GAP.source = "rehearsal";
  window.TRUST_GAP.rehearsal = true;
}

// Shown on the big screen next to the code people can scan.
window.TRUST_GAP.repo = "github.com/cruisethecity/trust-gap";

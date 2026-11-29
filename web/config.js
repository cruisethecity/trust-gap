// Where the screens find the live system. Change these two lines to point
// the same pages at a different deployment.
window.TRUST_GAP = {
  api: "https://iey4mby80b.execute-api.us-east-1.amazonaws.com",
  // Stored on each run so expo plays can be told apart from site plays.
  source: "expo",
};

// Shown on the big screen next to the code people can scan.
window.TRUST_GAP.repo = "github.com/cruisethecity/trust-gap";

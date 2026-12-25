// Visitor statistics: self-hosted Matomo, reached through a first-party
// proxy so no request carries the tracker's own name. No cookies are set.
// Loaded with extra_javascript, after the theme bundle. With navigation.instant a click swaps the page
// without a reload and document$ emits again; it emits once on first load,
// so one subscription counts every page. Without document$ (no theme
// bundle) the page is counted once.
(function () {
  var tracker = "https://codstats.nl/a/p.php";
  // Always push through window._paq: once the tracker has loaded it replaces
  // the array with its own object, and pushes to a saved array reference are
  // silently lost, which drops every page after the first.
  function paq(command) {
    window._paq.push(command);
  }
  window._paq = window._paq || [];
  paq(["disableCookies"]);
  paq(["setTrackerUrl", tracker]);
  paq(["setSiteId", "7"]);
  paq(["enableLinkTracking"]);

  var last = null;
  function track() {
    var url = location.href.split("#")[0];
    if (url === last) return;
    if (last) paq(["setReferrerUrl", last]);
    last = url;
    paq(["setCustomUrl", url]);
    paq(["setDocumentTitle", document.title]);
    paq(["trackPageView"]);
  }
  // The theme creates document$ while its bundle starts up, which can be after
  // this file runs, so choose only once the document has finished parsing.
  function start() {
    if (window.document$ && typeof window.document$.subscribe === "function") {
      window.document$.subscribe(track);
    } else {
      track();
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }

  var script = document.createElement("script");
  script.async = true;
  script.src = tracker;
  document.head.appendChild(script);
})();

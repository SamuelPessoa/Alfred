'use strict';
function trustedSender(event, origin, contents) {
  return event.sender === contents && event.senderFrame === contents.mainFrame && new URL(event.senderFrame.url).origin === origin;
}
function allowedNavigation(url, origin) {
  try { return new URL(url).origin === origin; } catch { return false; }
}
module.exports = {trustedSender, allowedNavigation};

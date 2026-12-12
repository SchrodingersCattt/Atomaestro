/* Await server observations before advancing browser gestures.

The predicate is checked before any sleep. The 200 ms pause is only the
gap between observations. The error names the elapsed time so a timeout
is a measurement, not an unlabeled skip.
*/
module.exports = async function waitForServerState(page, predicate, arg, {timeout = 20000} = {}) {
  const started = Date.now();
  const deadline = started + timeout;
  while (Date.now() < deadline) {
    if (await page.evaluate(predicate, arg)) return;
    await page.waitForTimeout(200);
  }
  const elapsed = Date.now() - started;
  throw new Error(`server state did not settle within ${timeout}ms after ${elapsed}ms`);
};

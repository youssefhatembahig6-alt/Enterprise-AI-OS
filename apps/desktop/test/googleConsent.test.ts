import assert from "node:assert/strict";
import { test } from "node:test";
import { consentUrlAllowed } from "../src/googleConsent";

const real = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x&state=s&code_challenge=c";

test("opens only Google's own consent page", () => {
  assert.equal(consentUrlAllowed(real, false), real);
  for (const bad of [
    "http://accounts.google.com/o/oauth2/v2/auth?x=1",
    "https://accounts.google.com.evil.test/o/oauth2/v2/auth",
    "https://accounts.google.com/o/oauth2/v2/auth/../token",
    "https://evil.test/?https://accounts.google.com/o/oauth2/v2/auth",
    "https://user:pw@accounts.google.com/o/oauth2/v2/auth",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "not a url",
    42,
    null,
  ]) {
    assert.equal(consentUrlAllowed(bad, true), null, String(bad));
  }
});

test("the local fake Google only when the API is local", () => {
  const fake = "http://localhost:8090/o/oauth2/v2/auth?client_id=fake";
  assert.equal(consentUrlAllowed(fake, false), null);
  assert.equal(consentUrlAllowed(fake, true), fake);
  assert.equal(consentUrlAllowed("http://127.0.0.1:8090/o/oauth2/v2/auth?a=1", true), "http://127.0.0.1:8090/o/oauth2/v2/auth?a=1");
  assert.equal(consentUrlAllowed("http://10.0.0.5:8090/o/oauth2/v2/auth", true), null);
  assert.equal(consentUrlAllowed("http://localhost:8090/other", true), null);
});

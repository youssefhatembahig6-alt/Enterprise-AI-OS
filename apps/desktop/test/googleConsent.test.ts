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

test("Atlassian's own consent page for Jira, nothing like it", () => {
  const jira = "https://auth.atlassian.com/authorize?audience=api.atlassian.com&client_id=x&state=s";
  assert.equal(consentUrlAllowed(jira, false), jira);
  for (const bad of [
    "http://auth.atlassian.com/authorize?x=1",
    "https://auth.atlassian.com.evil.test/authorize",
    "https://auth.atlassian.com/oauth/token",
    "https://evil.atlassian.net/authorize",
  ]) {
    assert.equal(consentUrlAllowed(bad, true), null, bad);
  }
});

test("desktop evidence links are limited to specific record pages", async () => {
  const { evidenceLink } = await import("../src/evidenceLink");
  for (const url of ["https://docs.google.com/document/d/abc-123/edit?tab=t.1",
    "https://demo.atlassian.net/browse/NT-5", "https://demo.slack.com/archives/C123/p12345"]) {
    assert.equal(evidenceLink(url), url);
  }
  for (const url of ["file:///etc/passwd", "https://demo.slack.com.evil.org/archives/C123/p12345",
    "https://demo.atlassian.net/browse/NT-5?redirect=bad", "https://docs.google.com/document/d/abc/edit?next=x",
    "https://someone@docs.google.com/document/d/abc/edit", "https://example.com", null]) {
    assert.equal(evidenceLink(url), null);
  }
});

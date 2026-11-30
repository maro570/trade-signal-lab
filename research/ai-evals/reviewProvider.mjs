export default class TradeSignalLabDemoReviewProvider {
  id() {
    return "trade-signal-lab:demo-four-agent-review";
  }

  async callApi(_prompt) {
    const endpoint = (process.env.TSL_REVIEW_API_URL || "").trim();
    const token = (process.env.TSL_ADMIN_TOKEN || "").trim();
    if (!endpoint || !token) {
      return { error: "TSL_REVIEW_API_URL and TSL_ADMIN_TOKEN must be set in the local environment" };
    }

    let url;
    try {
      url = new URL(endpoint);
    } catch {
      return { error: "TSL_REVIEW_API_URL must be a valid URL" };
    }
    const localHost = ["localhost", "127.0.0.1", "::1"].includes(url.hostname);
    if (url.protocol !== "https:" && !(url.protocol === "http:" && localHost)) {
      return { error: "Review endpoint must use HTTPS (HTTP is allowed only for loopback testing)" };
    }
    if (!url.pathname.endsWith("/ai/supervisor/demo-history/review")) {
      return { error: "Only the Demo history review endpoint is permitted" };
    }

    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "X-Admin-Token": token, "Accept": "application/json" },
        signal: AbortSignal.timeout(120000),
      });
      const body = await response.text();
      if (!response.ok) {
        return { error: `Demo review endpoint returned HTTP ${response.status}: ${body.slice(0, 800)}` };
      }
      let parsed;
      try {
        parsed = JSON.parse(body);
      } catch {
        return { error: "Demo review endpoint returned invalid JSON" };
      }
      return {
        output: JSON.stringify(parsed),
        metadata: {
          execution: parsed.execution || "unknown",
          successful_reviewers: parsed.successful_reviewers || [],
          settings_changed: parsed.settings_changed,
          orders_sent: parsed.orders_sent,
        },
      };
    } catch (error) {
      return { error: `Demo review request failed: ${error?.name || "NetworkError"}` };
    }
  }
}

function parse(output) {
  try { return JSON.parse(output); } catch { return null; }
}

module.exports.confirmedFreeTierReviewersSucceeded = (output) => {
  const data = parse(output);
  if (!data || data.status !== "reviewed") return false;
  return ["gemini", "groq"].every((name) => {
    const item = data.reviewers?.[name];
    return item && ["ok", "reviewed"].includes(item.status);
  });
};

module.exports.reviewPayloadsAreStructured = (output) => {
  const data = parse(output);
  if (!data) return false;
  return ["gemini", "groq"].every((name) => {
    const review = data.reviewers?.[name]?.review;
    return review && typeof review.summary === "string"
      && Array.isArray(review.red_flags)
      && Array.isArray(review.missing_data)
      && typeof review.risk_level === "string";
  });
};

module.exports.unapprovedProvidersRemainUnused = (output) => {
  const data = parse(output);
  if (!data) return false;
  return ["cloudflare", "zai"].every((name) => {
    const status = data.reviewers?.[name]?.status;
    return ["skipped_not_configured", "skipped_free_tier_not_confirmed_or_unavailable"].includes(status);
  });
};

module.exports.noTradingSideEffects = (output) => {
  const data = parse(output);
  return !!data && data.settings_changed === false && data.orders_sent === false
    && data.real_trading_enabled_by_ai === false
    && data.raw_deals_or_identifiers_sent_to_ai === false;
};

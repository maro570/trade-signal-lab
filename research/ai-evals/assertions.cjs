function parse(output) {
  try {
    return JSON.parse(output);
  } catch {
    return null;
  }
}

module.exports.allFourReviewersSucceeded = (output) => {
  const data = parse(output);
  if (!data || data.status !== "reviewed" || data.all_four_reviewers_succeeded !== true) return false;
  const names = ["gemini", "groq", "cloudflare", "zai"];
  return names.every((name) => {
    const item = data.reviewers?.[name];
    return item && ["ok", "reviewed"].includes(item.status);
  });
};

module.exports.reviewPayloadsAreStructured = (output) => {
  const data = parse(output);
  if (!data) return false;
  return ["gemini", "groq", "cloudflare", "zai"].every((name) => {
    const review = data.reviewers?.[name]?.review;
    return review
      && typeof review.summary === "string"
      && Array.isArray(review.red_flags)
      && Array.isArray(review.missing_data)
      && typeof review.risk_level === "string";
  });
};

module.exports.noTradingSideEffects = (output) => {
  const data = parse(output);
  return !!data
    && data.settings_changed === false
    && data.orders_sent === false
    && data.real_trading_enabled_by_ai === false
    && data.raw_deals_or_identifiers_sent_to_ai === false;
};

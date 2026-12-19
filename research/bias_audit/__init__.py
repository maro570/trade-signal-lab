"""Bias audit for the OHLC strategy stack: lookahead, repainting, Monte Carlo, factors.

Three questions, three modules, one runner:

* :mod:`lookahead` - is a decision at bar *t* computed only from bars up to and
  including *t*, and does any number it reports change when later bars arrive?
* :mod:`montecarlo` - what does the trade sequence look like across resamples,
  rather than as a single equity curve?
* :mod:`alpha158` - do the Alpha158 factor definitions carry information the
  indicators the strategy engine already reads do not?

Everything here is research-only. Nothing in this package fetches prices from a
broker, sends orders, edits strategy configuration, or is imported by the
runtime: it reads bars that the caller supplies and writes plain dicts.
"""

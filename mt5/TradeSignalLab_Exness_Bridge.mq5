// Trade Signal Lab - Exness MT5 data bridge (READ ONLY)
// Attach to an Exness MT5 chart. Configure WebRequest allow-list for your HTTPS backend.
#property strict
input string BackendUrl = "https://YOUR-BACKEND/exness/mt5/ingest";
input string BridgeToken = "SET_A_LONG_RANDOM_TOKEN";
input ENUM_TIMEFRAMES SourceTimeframe = PERIOD_M1;
input int CandleCount = 120;
input int TimerSeconds = 15;

string JsonEscape(string value) { StringReplace(value, "\\", "\\\\"); StringReplace(value, "\"", "\\\""); return value; }
string TfName(ENUM_TIMEFRAMES tf) {
   if(tf==PERIOD_M1) return "1m"; if(tf==PERIOD_M5) return "5m";
   if(tf==PERIOD_M15) return "15m"; if(tf==PERIOD_H1) return "1h"; return "";
}
int OnInit() {
   if(TfName(SourceTimeframe)=="" || CandleCount<60 || CandleCount>500 || StringLen(BridgeToken)<32 || StringFind(BackendUrl,"https://")!=0) return INIT_PARAMETERS_INCORRECT;
   EventSetTimer(MathMax(5,TimerSeconds)); SendSnapshot(); return INIT_SUCCEEDED;
}
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer() { SendSnapshot(); }
void SendSnapshot() {
   MqlRates rates[]; ArraySetAsSeries(rates,false);
   int copied=CopyRates(_Symbol,SourceTimeframe,0,CandleCount,rates);
   if(copied<60) { Print("MT5 bridge: waiting for at least 60 candles; got ",copied); return; }
   long tradeMode=AccountInfoInteger(ACCOUNT_TRADE_MODE);
   string mode=(tradeMode==ACCOUNT_TRADE_MODE_DEMO ? "demo" : "live");
   string json="{\"account_mode\":\""+mode+"\",\"broker_server\":\""+JsonEscape(AccountInfoString(ACCOUNT_SERVER))+"\",\"symbol\":\""+JsonEscape(_Symbol)+"\",\"timeframe\":\""+TfName(SourceTimeframe)+"\",\"candles\":[";
   for(int i=0;i<copied;i++) {
      if(i>0) json+=",";
      json+="{\"timestamp\":"+(string)(long)rates[i].time+",\"open\":"+DoubleToString(rates[i].open,_Digits)+",\"high\":"+DoubleToString(rates[i].high,_Digits)+",\"low\":"+DoubleToString(rates[i].low,_Digits)+",\"close\":"+DoubleToString(rates[i].close,_Digits)+",\"volume\":"+(string)rates[i].tick_volume+"}";
   }
   json+="]}";
   char data[], result[]; string responseHeaders;
   StringToCharArray(json,data,0,WHOLE_ARRAY,CP_UTF8); ArrayResize(data,ArraySize(data)-1);
   string headers="Content-Type: application/json\r\nX-MT5-Bridge-Token: "+BridgeToken+"\r\n";
   ResetLastError();
   int code=WebRequest("POST",BackendUrl,headers,10000,data,result,responseHeaders);
   if(code<200 || code>=300) Print("MT5 bridge POST failed. HTTP=",code," lastError=",GetLastError()," response=",CharArrayToString(result));
   else Print("Trade Signal Lab MT5 bridge accepted ",copied," candles for ",_Symbol," (",mode,")");
}

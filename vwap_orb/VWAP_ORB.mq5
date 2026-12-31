#property strict
#property version "1.00"
#include <Trade/Trade.mqh>
// Native five-minute EA. Trading enabled in Strategy Tester only by default.
input int ATRLength=14;
input double StopATR=1.0;
input double TargetBufferATR=0.1;
input double Lots=0.01;
input ulong Magic=930100;
input bool AllowLiveTrading=false;
input int BrokerWinterUTCOffsetHours=2;
enum BrokerClockDST { NoDST=0, EuropeanDST=1, UnitedStatesDST=2 };
input BrokerClockDST BrokerDST=EuropeanDST;
CTrade trade;
double atr=0, seed=0, previous=0, pv=0, vol=0, vw=0, oh=0, ol=0, extreme=0;
double orderATR=0, orderExtreme=0, fixedSL=0, fixedTP=0;
int seeds=0, count=0, direction=0, above=0, below=0, waitRegime=0, regime=0;
bool pending=false, rearm=false, managed=false;
ulong orderTicket=0;
datetime lastBar=0;
int dayKey=0;

datetime MakeDate(int y,int m,int d,int hour=0)
{
   MqlDateTime t={}; t.year=y; t.mon=m; t.day=d; t.hour=hour;
   return StructToTime(t);
}
int Sunday(int y,int m,int nth)
{
   MqlDateTime t; TimeToStruct(MakeDate(y,m,1),t);
   return 1+(7-t.day_of_week)%7+7*(nth-1);
}
bool USDST(datetime utc)
{
   MqlDateTime t; TimeToStruct(utc,t);
   return utc>=MakeDate(t.year,3,Sunday(t.year,3,2),7)
       && utc<MakeDate(t.year,11,Sunday(t.year,11,1),6);
}
bool EUDST(datetime utc)
{
   MqlDateTime t,u; TimeToStruct(utc,t);
   TimeToStruct(MakeDate(t.year,4,1)-86400,u);
   int march=u.day-u.day_of_week;
   TimeToStruct(MakeDate(t.year,11,1)-86400,u);
   int october=u.day-u.day_of_week;
   return utc>=MakeDate(t.year,3,march,1) && utc<MakeDate(t.year,10,october,1);
}
datetime ToUTC(datetime server)
{
   datetime base=server-BrokerWinterUTCOffsetHours*3600;
   bool summer=BrokerDST==EuropeanDST ? EUDST(base) : BrokerDST==UnitedStatesDST ? USDST(base) : false;
   return base-(summer?3600:0);
}
void Eastern(datetime server,MqlDateTime &ny)
{
   datetime utc=ToUTC(server);
   TimeToStruct(utc-(USDST(utc)?4:5)*3600,ny);
}
bool OwnPosition()
{
   return PositionSelect(_Symbol) && (ulong)PositionGetInteger(POSITION_MAGIC)==Magic;
}
double TickPrice(double price)
{
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   return NormalizeDouble(MathRound(price/tick)*tick,(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS));
}
bool TradeOK(bool sent)
{
   uint result=trade.ResultRetcode();
   if(!sent || (result!=TRADE_RETCODE_DONE && result!=TRADE_RETCODE_PLACED && result!=TRADE_RETCODE_NO_CHANGES))
   { Print("VWAP trade rejected: ",result," ",trade.ResultRetcodeDescription()); return false; }
   return true;
}
void Cancel()
{
   if(orderTicket!=0 && OrderSelect(orderTicket))
   {
      if(!TradeOK(trade.OrderDelete(orderTicket))) return;
   }
   orderTicket=0; pending=false;
}
void ResetSession()
{
   Cancel(); pv=0; vol=0; vw=0; oh=0; ol=0; count=0; direction=0;
   extreme=0; rearm=false; above=0; below=0; waitRegime=0; regime=0;
}
void UpdateATR(MqlRates &b)
{
   double tr=b.high-b.low;
   if(previous!=0) tr=MathMax(tr,MathMax(MathAbs(b.high-previous),MathAbs(b.low-previous)));
   if(seeds<ATRLength)
   { seed+=tr; seeds++; if(seeds==ATRLength) atr=seed/ATRLength; }
   else atr=(atr*(ATRLength-1)+tr)/ATRLength;
   previous=b.close;
}
void ManageFill()
{
   if(OwnPosition())
   {
      if(!managed)
      {
         int d=PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY?1:-1;
         double entry=PositionGetDouble(POSITION_PRICE_OPEN);
         fixedSL=TickPrice(entry-d*StopATR*orderATR);
         fixedTP=TickPrice(orderExtreme-d*TargetBufferATR*orderATR);
         pending=false; orderTicket=0; direction=0; rearm=true;
         if(d*(fixedTP-entry)<=0)
         { TradeOK(trade.PositionClose(_Symbol)); return; }
         // Retry on later ticks if broker rejects the protective-level update.
         if(TradeOK(trade.PositionModify(_Symbol,fixedSL,fixedTP))) managed=true;
      }
   }
   else if(managed)
   { managed=false; direction=0; pending=false; rearm=true; }
   else if(orderTicket!=0 && !OrderSelect(orderTicket))
   { orderTicket=0; pending=false; direction=0; rearm=true; }
}
void SubmitLimit()
{
   if(!pending || atr<=0 || PositionSelect(_Symbol)) return;
   double limit=TickPrice(vw);
   double stop=TickPrice(limit-direction*StopATR*atr);
   double target=TickPrice(extreme-direction*TargetBufferATR*atr);
   MqlTick tick; if(!SymbolInfoTick(_Symbol,tick)) return;
   // Never chase an already crossed or unprofitable first-touch order.
   if(direction*(target-limit)<=0 || (direction==1 && tick.ask<=limit) || (direction==-1 && tick.bid>=limit))
   { Cancel(); direction=0; rearm=true; return; }
   orderATR=atr; orderExtreme=extreme;
   if(orderTicket!=0 && OrderSelect(orderTicket))
   {
      if(!TradeOK(trade.OrderModify(orderTicket,limit,stop,target,ORDER_TIME_GTC,0)))
      { Cancel(); direction=0; rearm=true; }
   }
   else
   {
      bool sent=direction==1 ? trade.BuyLimit(Lots,limit,_Symbol,stop,target,ORDER_TIME_GTC,0,"NY VWAP")
                            : trade.SellLimit(Lots,limit,_Symbol,stop,target,ORDER_TIME_GTC,0,"NY VWAP");
      if(TradeOK(sent)) orderTicket=trade.ResultOrder();
      else { pending=false; direction=0; rearm=true; }
   }
}
void ProcessBar(MqlRates &b)
{
   double priorClose=previous;
   UpdateATR(b);
   MqlDateTime t; Eastern(b.time,t);
   int m=t.hour*60+t.min;
   if(m<570 || m>=960) return;
   int key=t.year*10000+t.mon*100+t.day;
   if(key!=dayKey)
   {
      ResetSession(); dayKey=key;
      if(m!=570) { Print("Waiting for next complete NY session"); return; }
   }
   if(count==0 && m!=570) return;
   double volume=b.real_volume>0?(double)b.real_volume:(double)b.tick_volume;
   if(volume<=0) { Print("Missing volume; disabling session"); count=0; Cancel(); return; }
   pv+=(b.high+b.low+b.close)/3*volume; vol+=volume; vw=pv/vol;
   if(waitRegime==-1 && b.high>=vw && b.close<vw) { regime=-1; waitRegime=0; }
   else if(waitRegime==1 && b.low<=vw && b.close>vw) { regime=1; waitRegime=0; }
   below=b.close<vw?below+1:0; above=b.close>vw?above+1:0;
   if(below==3) waitRegime=-1; else if(above==3) waitRegime=1;
   if((waitRegime==-1 && b.close>vw)||(waitRegime==1 && b.close<vw)) waitRegime=0;
   if(m<600)
   { oh=count==0?b.high:MathMax(oh,b.high); ol=count==0?b.low:MathMin(ol,b.low); count++; return; }
   if(m==955) { Cancel(); if(OwnPosition()) TradeOK(trade.PositionClose(_Symbol)); direction=0; return; }
   if(PositionSelect(_Symbol) || count!=6 || oh<=ol) return;
   if(rearm) { if(b.close>=ol && b.close<=oh) rearm=false; return; }
   if(direction==0)
   {
      bool up=priorClose<=oh && b.high>oh, down=priorClose>=ol && b.low<ol;
      if(up!=down) { direction=up?1:-1; extreme=up?b.high:b.low; }
   }
   if(direction==0) return;
   extreme=direction==1?MathMax(extreme,b.high):MathMin(extreme,b.low);
   if(direction*(b.close-vw)<0 && !pending)
   { direction=0; rearm=true; return; }
   double width=oh-ol;
   bool extended=direction==1?extreme>=oh+width:extreme<=ol-width;
   if(extended && atr>0) { pending=true; SubmitLimit(); }
}
int OnInit()
{
   if(!MQLInfoInteger(MQL_TESTER) && !AllowLiveTrading)
   { Print("Live trading disabled. Use Strategy Tester."); return INIT_PARAMETERS_INCORRECT; }
   if(ATRLength<1 || StopATR<=0 || TargetBufferATR<0 || Lots<=0) return INIT_PARAMETERS_INCORRECT;
   if(PositionSelect(_Symbol)) { Print("Start flat for this symbol"); return INIT_FAILED; }
   trade.SetExpertMagicNumber(Magic);
   trade.SetTypeFillingBySymbol(_Symbol);
   // Seed ATR with completed history; session state starts at the next 09:30 bar.
   MqlRates bars[];
   int n=CopyRates(_Symbol,PERIOD_M5,1,MathMax(ATRLength*10,2000),bars);
   if(n<ATRLength) { Print("Insufficient ATR history"); return INIT_FAILED; }
   for(int i=0;i<n;i++) UpdateATR(bars[i]);
   lastBar=iTime(_Symbol,PERIOD_M5,0);
   EventSetTimer(1);
   return INIT_SUCCEEDED;
}
void EndOfDay()
{
   MqlDateTime t; Eastern(TimeTradeServer(),t);
   if(t.hour*60+t.min>=960)
   { Cancel(); if(OwnPosition()) TradeOK(trade.PositionClose(_Symbol)); direction=0; }
}
void OnTimer() { ManageFill(); EndOfDay(); }
void OnTick()
{
   ManageFill(); EndOfDay();
   datetime current=iTime(_Symbol,PERIOD_M5,0);
   if(current==lastBar) return;
   MqlRates b[1];
   if(CopyRates(_Symbol,PERIOD_M5,1,1,b)!=1) return;
   if(lastBar!=0 && current-lastBar!=300)
   {
      MqlDateTime t; Eastern(b[0].time,t);
      if(t.hour*60+t.min>=570 && t.hour*60+t.min<960 && t.hour*60+t.min!=570)
      { Cancel(); count=0; Print("Missing M5 bars; session disabled"); }
   }
   lastBar=current;
   ProcessBar(b[0]);
   Comment("NY VWAP ORB\nVWAP: ",DoubleToString(vw,_Digits)," ATR: ",DoubleToString(atr,_Digits),
           "\nDirection: ",direction," pending: ",pending," confirmed regime: ",regime);
}
void OnDeinit(const int reason) { EventKillTimer(); Comment(""); }

using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using System.Windows.Input;
using System.ServiceProcess;
using System.Diagnostics;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using static Rema.Desktop.Ui;

namespace Rema.Desktop {
internal sealed partial class MainWindow:Window {
    readonly Journal journal=new Journal();
    readonly DispatcherTimer timer=new DispatcherTimer{Interval=TimeSpan.FromSeconds(30)};
    readonly ServiceController controller=new ServiceController("REMAParser", Paths.Local?".":Paths.Server);
    readonly Grid host=GridOf("208 *");
    readonly Border nav=new Border{Background=B(Navy)},content=new Border{Background=B(Paper)};
    readonly Dictionary<string,Button> links=new Dictionary<string,Button>();
    readonly TextBlock refreshed=Txt("",12,Muted);
    readonly Action<string> note;
    Snapshot data=new Snapshot();
    string status="Проверяем", route="home", chosen="", source="", jobMessage="";
    bool fetching,polling;
    int limit=24;
    Process job;
    Action reloadLog;
    DateTime logUpdated;
    void ManualRefresh() {
        reloadLog?.Invoke();
        Refresh();
    }
    public MainWindow() {
        Title="REMA Парсер";
        FontFamily=new FontFamily("Segoe UI");
        Width=Math.Min(1250,SystemParameters.WorkArea.Width-18);
        Height=Math.Min(828,SystemParameters.WorkArea.Height-20);
        MinWidth=Math.Min(1010,Width); MinHeight=Math.Min(640,Height);
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        UseLayoutRounding=true; SnapsToDevicePixels=true;
        TextOptions.SetTextFormattingMode(this,TextFormattingMode.Display);
        Language=System.Windows.Markup.XmlLanguage.GetLanguage("ru-RU");
        Background=B(Paper);
        host.Put(nav);host.Put(content,1);Content=host;
        note=message=>MessageBox.Show(this,message,"REMA Парсер",MessageBoxButton.OK,MessageBoxImage.Information);
        Loaded+=(s,e)=>{Draw();Refresh();timer.Start();};
        timer.Tick+=(s,e)=>Refresh();
        Closing+=(s,e)=>{if(sending){e.Cancel=true;note("Дождитесь подтверждения команды от сервера.");}};
        Closed+=(s,e)=>{timer.Stop();if(!polling)controller.Dispose();};
        PreviewKeyDown+=(s,e)=>{if(e.Key==Key.F5){ManualRefresh();e.Handled=true;}};
    }
    async void PollService() {
        if(polling || sending)return;
        polling=true;
        var state=await Task.Run(()=>{
            try {
                return Server.Status(controller);
            } catch {return "Нет связи";}
        });
        polling=false;
        if(!IsLoaded){controller.Dispose();return;}
        if(state!=status && !sending){status=state;if(ServerView)Draw();}
    }
    async void Refresh() {
        if(sending)return;
        PollService();
        if(fetching)return;
        fetching=true;refreshed.Text="Обновление…";
        try {
            int take=limit;
            bool readingActive=route=="log" && Selected()?.Active==true;
            var fresh=await Task.Run(()=>journal.Load(take));
            if(fresh.Runs.Count==0 && fresh.Error!="" && data.Runs.Count>0)
                data.Error=fresh.Error+" Показаны предыдущие результаты.";
            else data=fresh;
            timer.Interval=TimeSpan.FromSeconds(data.Service?.Busy==true || data.Service?.phase=="hold" ? 5 : 30);
            if(route=="home"||route=="stats"||route=="history"||route=="access"||route=="service"||route=="new" && !FormOpen()) Draw();
            if(route=="log" && (readingActive || Selected()?.Active==true)) reloadLog?.Invoke();
        } catch {data.Error="Сервер недоступен. Проверьте подключение и повторите обновление.";if(route=="home")Draw();}
        finally {fetching=false;refreshed.Text=UpdatedText();}
    }
    string UpdatedText(){
        var stamp=route=="log"?logUpdated:data.Updated;
        return stamp==default(DateTime)?"Ожидание данных":"Обновлено в "+stamp.ToString("HH:mm:ss");
    }
    void Go(string page,Run run=null,string site="") {
        if(page=="new"){destination=0;values[5]=0;}
        route=page; reloadLog=null;
        chosen=run?.Path??""; source=site;
        Draw(false);
    }
    Run Selected()=>data.Runs.FirstOrDefault(x=>x.Path==chosen)??data.Latest??data.Runs.FirstOrDefault();
    Button NavItem(string id,string icon,string label,Action action,bool current=false) {
        var row=Stack(true);
        var color=current?White:"#C0CEE0";
        row.Put(Icon(icon,16,current?"#62E7CA":color).Gap(0,0,13));
        row.Put(Txt(label,14,color,current));
        var b=Click(row,action,current?"#204A53":Navy,current?"#23515A":"#20354E",8);
        b.Height=42;b.Padding=new Thickness(14,0,6,0);b.Gap(0,0,0,4);
        links[id]=b;
        return b;
    }
    void Sidebar() {
        links.Clear();
        var g=GridOf("*","a * a");
        var upper=g.Put(Stack().Gap(14,21,14));
        var logo=upper.Put(Stack(true).Gap(10,0,0,29));
        logo.Put(Brand());
        var name=logo.Put(Stack().Mid().Gap(12));
        name.Put(Txt("REMA",20,White,true));name.Put(Txt("Парсер",12,Dim));
        upper.Put(Txt("МОНИТОРИНГ",10,Dim,true).Gap(14,0,0,12));
        upper.Put(NavItem("home","\uE80F","Обзор",()=>Go("home"),route=="home"));
        upper.Put(NavItem("stats","\uE9D2","Статистика",()=>Go("stats"),route=="stats"));
        upper.Put(NavItem("market","\uE707","Карта и рынок",OpenMarket));
        upper.Put(NavItem("service","\uE9D9","Служба",()=>Go("service"),route=="service"));
        upper.Put(NavItem("history","\uE81C","История сборов",()=>Go("history"),route=="history"||route=="report"));
        upper.Put(NavItem("log","\uE8A5","Журнал",()=>Go("log"),route=="log"));
        upper.Put(Txt("ИНСТРУМЕНТЫ",10,Dim,true).Gap(14,19,0,12));
        upper.Put(NavItem("access","\uE72E","Доступ к сайтам",()=>Go("access"),route=="access"));
        upper.Put(NavItem("exports","\uE896","Выгрузки",()=>OpenFolder("exports")));
        upper.Put(NavItem("media","\uEB9F","Медиаархив",()=>OpenFolder("media")));
        upper.Put(NavItem("folder","\uE8B7","Папка парсера",()=>OpenFolder("")));
        var bottom=g.Put(Stack().Gap(23,0,15,16),0,2);
        bottom.Put(new Border{Background=B("#2B405A"),Height=1}.Gap(0,0,8,17));
        var label=bottom.Put(Stack(true));label.Put(Icon("\uE968",14,Dim).Gap(0,0,8));label.Put(Txt("Сервер",12,Dim));
        bottom.Put(Txt(Paths.Server,13,White,true).Gap(0,6));
        bottom.Put(Txt("Томск  ·  UTC+7",12,Dim).Gap(0,5));
        nav.Child=new ScrollViewer{Content=g,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
    }
    void Draw(bool keepScroll=true) {
        double offset=keepScroll?(content.Child as ScrollViewer)?.VerticalOffset??0:0;
        Sidebar();
        var sc=new ScrollViewer{VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
        var wrap=Stack().Gap(30,23,30,26);
        sc.SizeChanged+=(s,e)=>{
            if(!e.WidthChanged || e.NewSize.Width<=0)return;
            var scale=Math.Min(1.0,e.NewSize.Width/802.0);
            wrap.LayoutTransform=scale==1.0 ? Transform.Identity : new ScaleTransform(scale,scale);
        };
        sc.Content=wrap; content.Child=sc;
        string heading=route=="home"?"Обзор":route=="stats"?"Статистика":route=="history"?"История сборов":route=="report"?"Отчёт о сборе":
           route=="log"?"Журнал":route=="access"?"Доступ к сайтам":route=="service"?"Служба":"Новый сбор";
        var top=wrap.Put(GridOf("* a a a").Gap(0,0,0,18));
        top.Put(Txt(heading,27,Ink,true));
        if(refreshed.Parent is Panel old)old.Children.Remove(refreshed);
        refreshed.Text=fetching?"Обновление…":UpdatedText();top.Put(refreshed.Gap(0,0,12),1);
        var refresh=top.Put(Btn("",ManualRefresh,"\uE72C"),2);
        refresh.ToolTip="Обновить (F5)";refresh.Width=40;refresh.Padding=new Thickness(0);
        System.Windows.Automation.AutomationProperties.SetName(refresh,"Обновить");
        if(route!="new") top.Put(Btn("Новый сбор",()=>Go("new"),"\uE710",true).Gap(12),3);
        if(data.Error!="")wrap.Put(Box(Para(data.Error,13,"#844B0A"),"#FFF1D8",9,12).Gap(0,0,0,12));
        if(route=="home" && data.Market!="") {
            var alerts=GridOf("* a","a");
            alerts.Put(Para(data.Market,13,"#115958").Mid().Gap(0,0,12));
            alerts.Put(Btn("Карта и рынок",OpenMarket,"\uE707"),1);
            wrap.Put(Box(alerts,"#E1F4F1",9,12).Gap(0,0,0,12));
        }
        if(ServerView && serverMessage!="")wrap.Put(Box(Para(serverMessage,14,Ink),sending?"#E8F3FF":serverError?"#FFF1D8":"#DEF5EE",9,13).Gap(0,0,0,12));
        if(route=="home") {
            ServiceCard(wrap);
            if(data.Service?.Manual==true || data.Service?.mode=="recovery")ServerReport(wrap);
            if(data.Latest!=null) Summary(wrap,data.Latest,true);
            else if(data.Runs.Count>0)wrap.Put(Para("В загруженной истории есть только повторные запуски. Посмотрите их в разделе «Статистика».").Gap(0,20));
            else Empty(wrap);
        } else if(route=="stats") Statistics(wrap);
        else if(route=="history") History(wrap);
        else if(route=="log") ShowLog(wrap);
        else if(route=="report") {
            wrap.Put(Btn("К истории",()=>Go("history"),"\uE72B",false,true).Left());
            if(Selected()!=null) Summary(wrap,Selected(),false);else Empty(wrap);
        } else if(route=="access") Access(wrap);
        else if(route=="service") ServicePage(wrap);
        else NewRun(wrap);
        if(offset>0)sc.ScrollToVerticalOffset(offset);
    }
    void Empty(StackPanel p) {
        string msg=data.Updated==default(DateTime)?"Читаем журналы с сервера…":"Нет доступных журналов сбора.";
        p.Put(Box(Txt(msg,15,Muted),White,12,24,Line).Gap(0,20));
    }
    void ServiceCard(StackPanel p) {
        var plan=data.Plan;
        bool ok=status=="Работает",unknown=status=="Проверяем"||status=="Нет связи";
        string primary=ok?"#087B68":unknown?"#44628A":"#B5373A";
        var g=GridOf("50 1.3* 1 1.05* 1 1* a");
        var icon=GridOf();icon.Width=icon.Height=40; icon.Put(Icon("\uE9D9",20,White));
        g.Put(Box(icon,primary,12).Mid().Left());
        var main=g.Put(Stack().Mid().Gap(5,0,8),1);
        var label=main.Put(Stack(true));
        label.Put(Txt(status=="Проверяем"?"Проверяем службу…":status=="Нет связи"?"Статус недоступен":
             "Служба "+status.ToLowerInvariant(),16,Ink,true));
        main.Put(Txt((data.Service?.Busy??plan.Collecting) && ok?"Идёт сбор данных":"REMAParser  ·  Windows",12,Muted).Gap(0,4));
        for(int i=2;i<=4;i+=2)g.Put(new Border{Width=1,Height=38,Background=B(ok?"#C5E5DF":Line)}.Mid(),i);
        var upcoming=g.Put(Stack().Mid().Gap(21,0,6),3);
        upcoming.Put(Txt("Следующий сбор",12,Muted));
        var due=plan.Next;
        string time=!ok&&!unknown?"Приостановлен":!due.HasValue?plan.Collecting?"После завершения":"Нет данных":
                    due.Value<Paths.Now?"Ожидание запуска":Paths.Day(due.Value)+", "+due.Value.ToString("HH:mm");
        upcoming.Put(Txt(time,16,Ink,true).Gap(0,4));
        var cadence=g.Put(Stack().Mid().Gap(21,0,0),5);
        cadence.Put(Txt("Пауза после сбора",12,Muted));
        cadence.Put(Txt(plan.Minutes>0?(plan.Minutes%60==0?plan.Minutes/60+" ч":plan.Minutes+" мин"):"Нет данных",16,Ink,true).Gap(0,4));
        if(route=="home")g.Put(Btn("Управление",()=>Go("service"),"\uE713"),6);
        p.Put(Box(g,ok?"#E8F7F2":unknown?"#EFF4FA":"#FFF1F1",12,18,ok?"#C7E9DE":Line));
    }
    void Summary(StackPanel p,Run run,bool home) {
        var h=p.Put(GridOf("a a * a").Gap(0,23,0,13));
        h.Put(Txt(home?(run.Active?"Текущий сбор":run.Full?"Последний полный сбор":"Последний сбор"):run.Start.ToString("dd MMMM yyyy"),19,Ink,true));
        h.Put(Badge(run.State).Gap(12),1);
        h.Put(Txt((home?Paths.Day(run.Start)+"  ·  ":"")+run.TimeRange,13,Muted).Right().Gap(5,0,10),2);
        h.Put(Btn("Журнал",()=>Go("log",run),"\uE8A5",false,true),3);
        var stats=p.Put(GridOf("* 12 * 12 * 12 *"));
        string[] labels={"Обработано","Новых записей","Обновлено","Записей о ценах"};
        string[] colors={"#008E80","#4262CB","#8A62CC","#D7852C"};
        Func<Run,int>[] get={x=>x.Total,x=>x.Added,x=>x.Updated,x=>x.Prices};
        for(int i=0;i<4;i++) {
            var stack=Stack();stack.Put(Txt(labels[i],13,Muted,true));
            var numbers=stack.Put(GridOf("a *").Gap(0,7));
            var shown=i==0||run.Db;
            numbers.Put(Txt(shown?Paths.N(get[i](run)):"—",26,Ink,true).Gap(0,0,9));
            var recent=data.Runs.Where(x=>x.Full && !x.Manual && x.Start<=run.Start && x.Complete).Take(8).ToList();
            if(home && shown && recent.Count>1) {
                var chart=numbers.Put(new Viewbox{Child=Spark(recent.Select(get[i]),colors[i]),
                    StretchDirection=StretchDirection.DownOnly, MaxHeight=34}.Mid().Right(),1);
                chart.ToolTip=labels[i]+" за последние "+recent.Count+" сборов\n"+string.Join("  →  ",recent.AsEnumerable().Reverse().Select(get[i]).Select(Paths.N));
            }
            stats.Put(Box(stack,White,11,15,Line),i*2);
        }
        var card=Stack();
        var title=card.Put(GridOf("* a").Gap(19,13,16,12));
        title.Put(Txt("Площадки",17,Ink,true));
        title.Put(Txt("Выберите строку, чтобы открыть журнал",12,Muted),1);
        const string cols="1.26* 1.07* 0.88* 0.72* 0.88* 0.92* 20";
        var head=GridOf(cols).Gap(19,9,16,9);
        string[] fields={"Источник","Статус","Обработано","Новых","Обновлено","Длительность"};
        for(int i=0;i<fields.Length;i++)head.Put(Txt(fields[i],12,Muted,true),i);
        card.Put(Box(head,"#F5F8FB",0));
        foreach(var s in run.Sites) {
            var grid=GridOf(cols,"a a").Gap(19,12,16,12);
            var brand=grid.Put(Stack(true)); brand.Put(Mark(s));brand.Put(Txt(s.Title,15,Ink,true).Gap(11));
            grid.Put(Badge(!run.Active&&!run.Complete&&s.Started&&!s.Finished?"Не завершён":s.State),1);
            grid.Put(Txt(s.Started?Paths.N(s.Total):"—",15,Ink,true),2);
            grid.Put(Txt(s.Db?Paths.N(s.Added):"—"),3);
            grid.Put(Txt(s.Db?Paths.N(s.Updated):"—"),4);
            grid.Put(Txt(s.Seconds>0?Paths.Duration(s.Seconds):"—",13,Muted),5);
            grid.Put(Icon("\uE76C",13,Muted).Right(),6);
            if(s.Note!="") {
                var msg=grid.Put(Txt(s.Note,13,!s.Bad||s.Total>0?"#975D16":"#AE3B41").Gap(47,4,0,0),0,1);
                Grid.SetColumnSpan(msg,7);msg.ToolTip=s.Note;
            }
            card.Put(Rule());
            var b=card.Put(Click(grid,()=>Go("log",run,s.Id),White,"#F0F7F7",9));
            System.Windows.Automation.AutomationProperties.SetName(b,"Журнал "+s.Title);
        }
        p.Put(Box(card,White,12,0,Line).Gap(0,19));
        if(home) RecentChecks(p);
        if(!home && run.Result!="")p.Put(Box(Para("Коды завершения    "+run.Result,13),White,10,16,Line).Gap(0,16));
    }
    void RecentChecks(StackPanel p) {
        var info=data.Plan;
        if(info.Avito=="" && info.Cian=="")return;
        var g=GridOf("a * * a");
        g.Put(Txt("После сбора",14,Ink,true).Gap(0,0,20));
        Action<string,string,int> item=(name,value,column)=>{
            if(value=="")return;
            var line=GridOf("a *");
            bool fail=value.Contains("не пройдена")||value.Contains("ограничен");
            line.Put(Icon(fail?"\uE7BA":"\uE73E",15,fail?"#AC4B28":Teal));
            line.Put(Txt(name+" · "+value,13,Ink).Gap(8,0,6),1);line.ToolTip=value;
            g.Put(line,column);
        };
        item("Авито",info.Avito,1);item("Циан",info.Cian,2);
        g.Put(Btn("Доступ",()=>Go("access"),"\uE72E",false,true),3);
        var panel=Box(g,White,11,0,Line);
        panel.Padding=new Thickness(19,12,13,12);p.Put(panel.Gap(0,14));
    }
}
}

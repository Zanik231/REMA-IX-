using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using static Rema.Desktop.Ui;

namespace Rema.Desktop {
internal sealed partial class MainWindow {
    int statSite,statMetric;
    static readonly string[] Metrics={"Обработано","Карточек/мин","Новых записей"};
    static readonly string[] MetricColors={Teal,"#4464CA","#8557BD"};

    static string Age(DateTime started,DateTime now) {
        var age=now-started;
        if(age.TotalMinutes<0)return "Проверьте время";
        if(age.TotalDays>=1)return age.Hours==0?$"{age.Days} дн. назад":$"{age.Days} дн. {age.Hours} ч назад";
        if(age.TotalHours>=1)return age.Minutes==0?$"{age.Hours} ч назад":$"{age.Hours} ч {age.Minutes} мин назад";
        return age.TotalMinutes<1?"Только что":age.Minutes+" мин назад";
    }

    static string AttemptState(Run run,Source site) {
        if(run.Occupied)return "Пропущен";
        if(!site.Finished && !run.Active)return "Не завершён";
        return site.State;
    }

    void Statistics(StackPanel panel) {
        if(data.Runs.Count==0){Empty(panel);return;}
        var top=panel.Put(GridOf("* a").Gap(0,0,0,12));
        top.Put(Txt("Последний запуск каждой площадки",17,Ink,true));
        top.Put(Btn("История сборов",()=>Go("history"),"\uE81C",false,true),1);
        var sites=data.Runs[0].Sites;
        var card=Stack();
        const string cols="1.1* 1.4* 1* 1.08* 1.08* 16";
        var header=GridOf(cols).Gap(18,10,16,10);
        string[] labels={"Площадка","Запуск с записью в БД","Обработано","Карточек/мин","Статус"};
        for(int i=0;i<labels.Length;i++)header.Put(Txt(labels[i],12,Muted,true),i);
        card.Put(Box(header,"#EFF4FA",8));
        for(int i=0;i<sites.Length;i++) {
            var run=data.Attempts(i).FirstOrDefault();
            var saved=data.LastWrite(i);
            var site=run?.Sites[i]??sites[i];
            var grid=GridOf(cols,"a a").Gap(18,12,16,12);
            var name=grid.Put(Stack(true).Mid());
            name.Put(Mark(site));
            var identity=name.Put(Stack().Mid().Gap(10));
            identity.Put(Txt(site.Title,14,Ink,true));
            if(run!=null)identity.Put(Txt(run.Start.ToString("dd.MM  HH:mm"),11,Muted));
            var stamp=grid.Put(Stack().Mid(),1);
            stamp.Put(Txt(saved==null?"Нет в истории":Age(saved.Start,data.Updated),13,saved==null?Muted:Ink,true));
            if(saved!=null) {
                stamp.Put(Txt(saved.Start.ToString("dd.MM.yyyy   HH:mm"),12,Muted));
                stamp.ToolTip=saved.Label;
            }
            grid.Put(Txt(run!=null && (site.Count.HasValue || site.Total>0)?Paths.N(site.Total):"—",15,Ink,true),2);
            grid.Put(Txt(run==null?"—":site.RateText,15,Ink,true),3);
            grid.Put(Badge(run==null?"Нет данных":AttemptState(run,site)),4);
            card.Put(Rule());
            if(run==null){card.Put(grid);continue;}
            grid.Put(Icon("\uE76C",13).Right(),5);
            var details=grid.Put(Stack().Gap(46),0,1);
            Grid.SetColumnSpan(details,6);
            if(site.Note!="")details.Put(Para(site.Note,13,site.Bad?"#AA3939":"#895814").Gap(0,5));
            if(site.Skips!="")details.Put(Para(site.Skips,12).Gap(0,4));
            var open=card.Put(Click(grid,()=>Go("log",run,site.Id),White,"#F0F7F7",8));
            open.ToolTip="Журнал площадки   ·   "+run.Label;
            System.Windows.Automation.AutomationProperties.SetName(open,"Журнал "+site.Title);
        }
        panel.Put(Box(card,White,12,0,Line));
        panel.Put(Para("Запись в БД учитывает новые, обновлённые и снятые объявления. Время начала указано по Томску.",12).Gap(1,8));

        var chart=Stack();
        var tools=chart.Put(GridOf("a * a"));
        tools.Put(Selector(sites.Select(s=>s.Title).ToArray(),statSite,i=>statSite=i));
        tools.Put(Selector(Metrics,statMetric,i=>statMetric=i),2);
        var attempts=data.Attempts(statSite).Where(r=>r.Sites[statSite].Finished)
            .Take(8).Reverse().ToArray();
        if(attempts.Length==0)chart.Put(Para("В загруженной истории нет результатов этой площадки.").Gap(0,22,0,10));
        else Chart(chart,attempts);
        panel.Put(Box(chart,White,12,16,Line).Gap(0,16));
        var footer=panel.Put(GridOf("* a").Gap(0,9));
        footer.Put(Para("До восьми последних запусков площадки. Нажмите столбец, чтобы открыть журнал.",12));
        if(data.HasMore)footer.Put(Btn("Загрузить ещё",()=>{limit+=24;Refresh();},"\uE70D",false,true),1);
    }

    StackPanel Selector(string[] labels,int active,Action<int> select) {
        var row=Stack(true);
        for(int i=0;i<labels.Length;i++) {
            int index=i;
            bool on=i==active;
            var tab=Click(Txt(labels[i],13,on?White:Muted,true).Gap(12,7,12,8),()=>{
                select(index);Draw();
            },on?Teal:White,on?"#00665C":"#EAF3F3");
            System.Windows.Automation.AutomationProperties.SetName(tab,labels[i]);
            row.Put(tab);
        }
        return row;
    }

    static double? Value(Source s,int metric) {
        if(metric==1)return s.Rate;
        if(metric==2)return s.Db?s.Added:(double?)null;
        return s.Count;
    }

    void Chart(StackPanel chart,Run[] attempts) {
        var values=attempts.Select(r=>Value(r.Sites[statSite],statMetric)).ToArray();
        if(values.All(v=>!v.HasValue)) {
            string reason=statMetric==1?"Чтобы рассчитать скорость, нужны обработанные карточки и длительность обхода.":
                statMetric==2?"В последних запусках площадки нет отчётов о записи в базу.":"Нет данных о количестве обработанных карточек.";
            chart.Put(Para(reason,13).Gap(0,22,0,10));
            return;
        }
        var max=values.Max()??0;
        var graph=chart.Put(GridOf(string.Join(" ",Enumerable.Repeat("*",8))).Gap(0,15,0,0));
        for(int i=0;i<attempts.Length;i++) {
            var run=attempts[i];
            var site=run.Sites[statSite];
            var value=values[i];
            var text=!value.HasValue?"—":statMetric==1?site.RateText:Paths.N((int)value.Value);
            var column=GridOf("*","112 1 a");
            var bar=column.Put(Stack());
            bar.VerticalAlignment=VerticalAlignment.Bottom;
            bar.Put(Txt(text,13,value.HasValue?Ink:Muted,true).Gap(0,0,0,5)).TextAlignment=TextAlignment.Center;
            var height=value>0?Math.Max(4,value.Value/max*84):2;
            bar.Put(new Border{Background=B(value>0?MetricColors[statMetric]:Line),Height=height,
                MaxWidth=40,CornerRadius=new CornerRadius(5,5,0,0)});
            column.Put(Rule(),0,1);
            var axis=column.Put(Stack().Gap(0,5),0,2);
            axis.Put(Txt(run.Start.ToString("HH:mm"),13,Ink,true)).TextAlignment=TextAlignment.Center;
            axis.Put(Txt(run.Start.ToString("dd.MM"),11,Muted)).TextAlignment=TextAlignment.Center;
            var btn=graph.Put(Click(column,()=>Go("log",run,site.Id),White,"#F2F6FB",5),i);
            var hint=site.Title+"   ·   "+run.Start.ToString("dd.MM.yyyy HH:mm")+
                (run.Recovery?"   ·   Повтор":"")+"\n"+AttemptState(run,site)+"   ·   "+Metrics[statMetric]+" — "+text;
            if(site.Seconds>0)hint+="   ·   "+Paths.Duration(site.Seconds);
            if(site.Note!="")hint+="\n"+site.Note;
            if(site.Skips!="")hint+="\n"+site.Skips;
            btn.ToolTip=hint;
            System.Windows.Automation.AutomationProperties.SetName(btn,hint);
        }
    }
}
}

using System;
using System.IO;
using System.Linq;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Collections.Generic;
using static Rema.Desktop.Ui;

namespace Rema.Desktop {
internal sealed partial class MainWindow {
    void History(StackPanel p) {
        var top=p.Put(GridOf("* a").Gap(0,0,0,14));
        top.Put(Txt($"Загружено запусков — {data.Runs.Count}. Время указано по Томску.",13,Muted));
        top.Put(Btn("Папка журналов",()=>OpenFolder("logs"),"\uE8B7",false,true),1);
        if(data.Runs.Count==0){Empty(p);return;}
        const string cols="1.25* 1* 1.2* 0.9* 0.75* 1* 18";
        var card=Stack();
        var header=card.Put(GridOf(cols).Gap(17,14,17,14));
        string[] labels={"Дата","Начало","Результат","Обработано","Новых","Время"};
        for(int i=0;i<labels.Length;i++)header.Put(Txt(labels[i],12,Muted,true),i);
        foreach(var run in data.Runs) {
            var g=GridOf(cols).Gap(17,13,17,13);
            g.Put(Txt(run.Start.ToString("dd.MM.yyyy"),14,Ink,true));
            var started=g.Put(Stack(),1);
            started.Put(Txt(run.Start.ToString("HH:mm:ss"),13));
            if(run.Recovery || run.Manual)started.Put(Txt(run.Recovery?"Повтор":run.Remote?"На сервере":"Локально",11,Muted));
            g.Put(Badge(run.State),2);
            g.Put(Txt(Paths.N(run.Total),14,Ink,true),3);
            g.Put(Txt(run.Db?Paths.N(run.Added):"—"),4);
            g.Put(Txt(run.Complete?Paths.Duration((run.End-run.Start).TotalSeconds):"—",13,Muted),5);
            g.Put(Icon("\uE76C",13).Right(),6);
            card.Put(Rule());
            var b=card.Put(Click(g,()=>Go("report",run),White,"#F1F8F8",6));
            b.ToolTip=run.Label+"   "+(run.Recovery?"Повторный сбор":run.Manual?"Ручной запуск":run.Full?"Полный сбор":"Отдельный запуск");
        }
        p.Put(Box(card,White,12,0,Line));
        if(data.HasMore) p.Put(Btn("Показать ещё",()=>{limit+=24;Refresh();},"\uE70D").Left().Gap(0,14));
    }
    ComboBox Choice(string[] options,int selected=0) {
        return new ComboBox{ItemsSource=options, SelectedIndex=selected, HorizontalContentAlignment=HorizontalAlignment.Left,
            VerticalContentAlignment=VerticalAlignment.Center, Height=37, MaxDropDownHeight=330,Background=B(White),
            Foreground=B(Ink),FontSize=14, Padding=new Thickness(9,4,9,4), BorderBrush=B(Line)};
    }
    void ShowLog(StackPanel p) {
        Run run=Selected();
        if(run==null){Empty(p);return;}
        var tools=p.Put(GridOf("2* 14 1* 14 a").Gap(0,0,0,13));
        var runs=tools.Put(Choice(data.Runs.Select(x=>x.Label).ToArray(),data.Runs.IndexOf(run)));
        string[] ids={"","ru09","avito","cian","issues"};
        var filter=tools.Put(Choice(new[]{"Все события","ru09","Авито","Циан","Только ошибки"},Math.Max(0,Array.IndexOf(ids,source))),2);
        tools.Put(Btn("Открыть файл",()=>OpenText(chosen),"\uE8A5"),4);
        var find=p.Put(GridOf("a * a").Gap(0,0,0,13));
        find.Put(Txt("Поиск по журналу",13,Muted,true).Gap(0,0,13));
        var input=find.Put(new TextBox{Height=34,BorderBrush=B("#CBD4E0"),Padding=new Thickness(10,4,10,4),
            VerticalContentAlignment=VerticalAlignment.Center,FontSize=14},1);
        var count=find.Put(Txt("",13,Muted).Gap(16),2);
        var lines=p.Put(new TextBox{IsReadOnly=true,FontFamily=new FontFamily("Consolas"),FontSize=13.5,BorderThickness=new Thickness(0),
            Height=Math.Max(310,ActualHeight-290),TextWrapping=TextWrapping.NoWrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility=ScrollBarVisibility.Auto, Background=B(Navy),Foreground=B("#E0EAF5"),Padding=new Thickness(17)});
        p.Put(Para("В окне показано до 4 МБ последних событий. Полный текст доступен через «Открыть файл».",12).Gap(0,10));
        string[] all=new string[0]; int version=0;
        Action apply=()=>{
            var term=input.Text.Trim(); string stage=ids[Math.Max(0,filter.SelectedIndex)]; source=stage;
            var rows=all.Where(l=>(term=="" || l.IndexOf(term,StringComparison.OrdinalIgnoreCase)>=0)
                && (stage=="" || (stage=="issues" ? Run.IsProblem(l) || l.Contains("Traceback") :
                    l.IndexOf("["+stage,StringComparison.OrdinalIgnoreCase)>=0 || l.Contains("— "+stage+" —")))).ToList();
            count.Text="Строк — "+Paths.N(rows.Count);
            lines.Text=rows.Count==0?"По выбранным условиям строк нет.":string.Join(Environment.NewLine,rows);
            lines.ScrollToEnd();
        };
        Action load=async ()=>{
            if(runs.SelectedIndex<0)return;
            var list=(List<Run>)runs.Tag;
            var current=list[runs.SelectedIndex];
            chosen=current.Path; var n=++version;
            lines.Text="Читаем журнал…";count.Text="";all=new string[0];
            try {
                var result=await Task.Run(()=>Paths.Read(current.Path).Split(new[]{'\n'},StringSplitOptions.RemoveEmptyEntries)
                    .Select(x=>Paths.Clean(x.TrimEnd('\r'))).ToArray());
                if(n!=version)return;
                all=result;apply();
                if(route=="log" && chosen==current.Path) {logUpdated=Paths.Now;refreshed.Text=UpdatedText();}
            } catch { if(n==version)lines.Text="Не удалось открыть журнал. Проверьте подключение к серверу."; }
        };
        reloadLog=load;
        runs.Tag=data.Runs;runs.SelectionChanged+=(s,e)=>load();
        filter.SelectionChanged+=(s,e)=>apply();input.TextChanged+=(s,e)=>apply();
        load();
    }
    void Access(StackPanel p) {
        p.Put(Para("Проверки доступа не запускают сбор объявлений. Пароль и код подтверждения вводите только на сайте.").Gap(0,0,0,18));
        if(!Paths.Local){
            var box=GridOf("* a");
            var desc=box.Put(Stack());
            desc.Put(Txt("Удалённый рабочий стол",16,Ink,true));
            desc.Put(Para("Для проверки на сервере подключитесь к "+Paths.Server+". Файлы лежат в C:\\SharedFiles\\REMA\\Parser.",13).Gap(0,5,16));
            box.Put(Btn("Подключиться",()=>Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"mstsc.exe"),"/v:"+Paths.Server)),"\uE968"),1);
            p.Put(Box(box,"#EAF4FD",12,20,"#D7E8F7").Gap(0,0,0,14));
        }
        foreach(var site in new[]{new Source("avito","Авито"),new Source("cian","Циан")}) {
            bool av=site.Id=="avito";
            var pane=Stack(); var line=pane.Put(GridOf("49 * a"));
            line.Put(Mark(site));line.Put(Txt(site.Title,18,Ink,true),1);
            line.Put(Txt(av?data.Plan.Avito:data.Plan.Cian,13,Muted),2);
            var file=av?"Проверить Авито на сервере.bat":"Проверить Циан на сервере.bat";
            string description=av?"В окне Chromium пройдите проверку, если её запросит Авито. Сессия службы обновится после появления объявлений.":"Проверка покажет, принимает ли Циан сохранённую сессию. Для нового входа используйте «Обновить вход».";
            pane.Put(Para(description+" Файл на сервере — «"+file+"».").Gap(0,13,0,15));
            var buttons=pane.Put(Stack(true));
            if(Paths.Local) buttons.Put(Btn("Проверить доступ",()=>RunBat(file),"\uE73E",true));
            else buttons.Put(Btn("Скопировать путь на сервере",()=>CopyServer(file),"\uE8C8"));
            if(!av)buttons.Put(Btn("Обновить вход",()=>RunBat("Вход в Циан для службы.bat"),"\uE72E").Gap(12));
            p.Put(Box(pane,White,12,20,Line).Gap(0,0,0,14));
        }
        p.Put(Btn("Открыть инструкцию",()=>OpenText(Path.Combine(Paths.Root,@"docs\windows-service.md")),"\uE8A5").Left());
    }
    internal static string ManualOptions(int site,int deal,int kind,int pages,int limitIndex,bool write,string stamp) {
        string selected=new[]{"all","ru09","avito","cian"}[site];
        string args="--source "+selected+" --operation "+new[]{"both","sale","rent"}[deal]+
            " --property-type "+new[]{"both","commercial","land"}[kind]+" --pages "+new[]{1,3,5,10}[pages];
        if(limitIndex!=3)args+=" --limit "+new[]{1,5,20}[limitIndex];
        if(site==0||site==2)args+=" --avito-browser";
        if(site==0||site==3)args+=" --cian-login";
        if(!write) args+=@" --no-db --export desktop\"+stamp+@"\result --media-dir exports\desktop\"+stamp+@"\media";
        else args+=" --media";
        args+=@" --log logs\manual_"+stamp+".log";
        if(site==0||site==3)args+=@" --cian-audit logs\manual_"+stamp+".cian.json";
        return args;
    }
    int destination;
    readonly int[] values=new int[6];
    readonly List<ComboBox> editors=new List<ComboBox>();
    bool FormOpen()=>route=="new" && editors.Any(box=>box.IsDropDownOpen);
    void NewRun(StackPanel p) {
        editors.Clear();
        bool remote=destination!=2;
        var form=Stack();
        var target=form.Put(GridOf("a *"));
        target.Put(Txt("Где запустить",16,Ink,true).Gap(0,0,20));
        var menu=target.Put(Choice(new[]{"На сервере · по параметрам","На сервере · полный сбор","На этом компьютере"},destination),1);
        editors.Add(menu);
        menu.SelectionChanged+=(s,e)=>{destination=menu.SelectedIndex;values[5]=0;Draw();};
        if(destination==1) {
            form.Put(Para("Служба обработает все разделы ru09, Авито и Циана до конца выдачи. Объявления и цены попадут в рабочую базу, фото и снимки — в медиаархив.").Gap(0,22,0,15));
            form.Put(Box(Para("Следующая пауза по расписанию начнётся после завершения полного сбора.",14,Ink),"#FFF2D9",9,16).Gap(0,0,0,20));
            form.Put(Btn("Полный сбор сейчас",FullCollection,"\uE768",true).Left()).IsEnabled=CanSend;
            if(!CanSend)form.Put(Para(Unavailable(),13).Gap(0,15));
            p.Put(Box(form,White,12,22,Line));
            p.Put(Btn("Управление службой",()=>Go("service"),"\uE713",false,true).Left().Gap(0,14));
            return;
        }
        form.Put(Para(remote?"Сбор выполнит служба на "+Paths.Server+". Расписание сохранится. Приложение можно закрыть после подтверждения запуска.":
            "Сбор запустится на этом компьютере с настройками общей папки Parser. Расписание службы на сервере сохранится.").Gap(0,14,0,19));
        int index=0;
        Func<Grid,int,string,string[],ComboBox> field=(grid,i,caption,entries)=>{
            var stack=grid.Put(Stack(),i);
            stack.Put(Txt(caption,13,Muted,true).Gap(0,0,0,7));
            int position=index++;
            var choice=stack.Put(Choice(entries,values[position]));
            editors.Add(choice);
            choice.SelectionChanged+=(s,e)=>values[position]=choice.SelectedIndex;
            return choice;
        };
        var first=form.Put(GridOf("* 16 * 16 *"));
        var site=field(first,0,"Площадка",new[]{"Все площадки","ru09","Авито","Циан"});
        var deal=field(first,2,"Тип сделки",new[]{"Продажа и аренда","Продажа","Аренда"});
        var kind=field(first,4,"Вид недвижимости",new[]{"Все виды","Коммерческая","Земля"});
        var second=form.Put(GridOf("* 16 * 16 *").Gap(0,19,0,17));
        var pages=field(second,0,"Страниц на раздел",new[]{"1","3","5","10"});
        var size=field(second,2,"Объявлений на раздел",new[]{"1","5","20","Без ограничения"});
        var mode=field(second,4,"Режим",new[]{"Проба без записи в БД","Запись в базу"});
        var notice=Para("",14,Ink);var info=form.Put(Box(notice,"#EDF7F5",9,16).Gap(0,6,0,20));
        Action showMode=()=>{
            var write=mode.SelectedIndex==1;
            info.Background=B(write?"#FFF2D9":"#EDF7F5");
            notice.Text=write?"Результаты попадут в рабочую базу и медиаархив. Перед запуском потребуется подтверждение.":
                @"Результаты пробы сохранятся отдельно в exports\desktop. "+(remote?"Записей в рабочей базе не будет.":"Циан и Авито могут запросить вход в окне Chromium.");
        };
        mode.SelectionChanged+=(s,e)=>showMode();showMode();
        var actions=form.Put(Stack(true));
        var launch=actions.Put(Btn(remote?"Запустить на сервере":job==null?"Запустить локально":"Идёт сбор…",()=>{
            if(remote?!CanSend:job!=null)return;
            bool write=mode.SelectedIndex==1;
            if(remote) {
                if(job!=null){note("Сначала дождитесь окончания локального сбора.");return;}
                var shown=data.Service;
                var request=Server.Command(write?"write":"trial",site.SelectedIndex,deal.SelectedIndex,kind.SelectedIndex,pages.SelectedIndex,size.SelectedIndex);
                if(write && !Confirm("Запись в рабочую базу","Запустить на сервере сбор с сохранением объявлений и цен?\n"+site.Text+" · "+deal.Text+" · "+kind.Text+
                    "\nСтраниц на раздел — "+pages.Text+". Объявлений — "+size.Text+"."))return;
                RunServer(shown,request);return;
            }
            if(write && MessageBox.Show(this,"Сохранить объявления и цены в рабочую базу?\n"+site.Text+" · "+deal.Text+" · "+kind.Text,
                   "Подтвердите запись",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
            var stamp=Paths.Now.ToString("yyyy-MM-dd_HH-mm-ss_ffffff");
            var args=ManualOptions(site.SelectedIndex,deal.SelectedIndex,kind.SelectedIndex,pages.SelectedIndex,size.SelectedIndex,write,stamp);
            StartCollection(args,stamp);
        },"\uE768",true));launch.IsEnabled=remote?CanSend:job==null;
        if(remote) {
            actions.Put(Btn("Управление службой",()=>Go("service"),"\uE713").Gap(12));
            if(!CanSend)form.Put(Para(Unavailable(),13).Gap(0,15));
            p.Put(Box(form,White,12,22,Line));
            if(data.Service?.Manual==true)ServerReport(p);
            return;
        }
        actions.Put(Btn("Проверить настройки",()=>RunBat("rema.bat","--check",true),"\uE713").Gap(12));
        form.Put(Para("Пока идёт сбор, оставьте открытым его окно. Одновременный запуск для одной площадки блокирует сам парсер.",13).Gap(0,16));
        p.Put(Box(form,White,12,22,Line));
        if(jobMessage!="")p.Put(Box(Para(jobMessage,14,Ink),White,10,16,Line).Gap(0,14));
        p.Put(Btn("Открыть меню парсера",()=>RunBat("rema.bat"),"\uE756",false,true).Left().Gap(0,14));
    }
    internal static ProcessStartInfo Command(string file,string flags="",bool pause=false) {
        string cmd="pushd \""+Paths.Root+"\" && call \""+file+"\" "+flags+(pause?" & pause":"");
        return new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"cmd.exe"),"/d /s /c \""+cmd+"\""){
            WorkingDirectory=Environment.SystemDirectory, UseShellExecute=false, CreateNoWindow=false};
    }
    async void StartCollection(string args,string stamp) {
        try {
            job=Process.Start(Command("rema.bat",args));var active=job;
            jobMessage="Запущен сбор. Журнал — manual_"+stamp+".log"; Draw();
            int rc=await Task.Run(()=>{active.WaitForExit();return active.ExitCode;});
            active.Dispose();job=null;
            jobMessage=rc==0?"Сбор завершён. Откройте «История сборов» для просмотра.":rc==8?"Площадка уже занята другим сбором.":"Запуск завершился с кодом "+rc+". Подробности в журнале.";
            if(route=="new")Draw();
            Refresh();
        } catch {job=null;note("Не удалось запустить парсер. Проверьте доступ к общей папке.");}
    }
    void RunBat(string script,string args="",bool pause=false)=>Start(Command(script,args,pause));
    void CopyServer(string file) {
        try {Clipboard.SetText(@"C:\SharedFiles\REMA\Parser\"+file);note("Путь скопирован. Вставьте его в адресную строку Проводника на сервере.");}
        catch{note("Не удалось записать путь в буфер обмена.");}
    }
    void OpenText(string path) {
        if(path!=null) Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"notepad.exe"),"\""+path+"\""));
    }
    void OpenFolder(string folder)=>Start(new ProcessStartInfo(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),"explorer.exe"),
        "\""+Path.Combine(Paths.Root,folder)+"\""));
    void OpenMarket() {
        var path=Path.Combine(Paths.Logs,"market","index.html");
        if(File.Exists(path)) Start(new ProcessStartInfo(path){UseShellExecute=true});
        else note("Отчёт ещё недоступен. Он появится после полного сбора. Для обновления из базы выполните rema.bat --market-report.");
    }
    void Start(ProcessStartInfo psi) {
        try{Process.Start(psi);}catch{note("Не удалось открыть файл или программу. Проверьте доступ к папке парсера.");}
    }
}
}

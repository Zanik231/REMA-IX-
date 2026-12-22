using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Windows;
using System.Windows.Media;
using System.Windows.Controls;
using System.Windows.Threading;
using System.Windows.Media.Imaging;
using System.Diagnostics;
using static Rema.Desktop.Ui;
namespace Rema.Desktop {
internal sealed partial class MainWindow {
    static void Check(bool v,string message) { if(!v)throw new Exception(message); }
    static void Layout(FrameworkElement e,int width,int height) {
        e.Measure(new Size(width,height));
        e.Arrange(new Rect(0,0,width,height));e.UpdateLayout();
    }
    static void CheckStatistics(DateTime now,string folder) {
        var saved=Run.Parse("recovery_x.log",now.AddMinutes(-42),now,@"[REMA] Повтор площадок по расписанию.
[avito/БД] {'inserted': 1, 'updated': 17, 'deactivated': 0, 'skipped': 1}
[avito/пропуски] Нет площади — 1
[avito] Пропущено уже сохранённых карточек: 23.
[avito] 120.0 сек. Статусы: {'найдено': 19}
Результат: avito=0");
        var dns=Run.Parse("recovery_y.log",now.AddMinutes(-12),now,@"[REMA] Повтор площадок по расписанию.
[avito/сеть] Ошибка DNS. Следующий запрос отложен.
[avito/БД] {'inserted': 0, 'updated': 0}
[avito] 5.0 сек. Статусы: {}
Результат: avito=3");
        var trial=Run.Parse("server_x.log",now.AddMinutes(-1),now,@"[avito] 22.0 сек. Статусы: {'найдено': 5}
Результат: avito=0");
        var full=Run.Parse("collect_x.log",now.AddHours(-2),now,@"[REMA] Полный сбор.
[ru09] Недавно проверено, без повторного запроса: 1705.
[ru09/БД] {'inserted': 1, 'updated': 38, 'skipped': 3}
[ru09] 26.0 сек. Статусы: {'найдено': 42}
[cian/пауза] Есть подключение Minecraft. Циан отложен до следующего цикла.
[cian] 1.1 сек. Статусы: {}
Результат: ru09=0, cian=0");
        var data=new Snapshot {Updated=now,Runs={trial,dns,saved,full}};
        Check(data.Latest==full && saved.Recovery && !saved.Full && saved.Label.Contains("Повтор"),"recovery log must not replace full run");
        Check(data.LastWrite(1)==saved && data.Attempts(1).First()==dns && data.LastWrite(2)==null,"freshness excludes trials and empty runs");
        Check(dns.Sites[1].Note.Contains("DNS") && Run.IsProblem("[avito/сеть] Ошибка DNS"),"network warning");
        Check(saved.Sites[1].Rate==9.5 && !dns.Sites[1].Rate.HasValue && !full.Sites[2].Rate.HasValue,"cards per minute");
        Check(full.Sites[0].Deferred==1705 && saved.Sites[1].Skips.Contains("23") && saved.Sites[1].Skips.Contains("Нет площади"),"skip reasons");
        var cian=Run.Parse("collect_c.log",now.AddHours(-2),now,@"[cian] Пропущено уже сохранённых карточек: 69.
[cian] Недавно проверено, без повторного запроса: 103.
Результат: cian=0").Sites[2];
        Check(cian.Skips.Contains("69") && cian.Skips.Contains("103"),"both Cian skip counters");
        Check(Age(now.AddMinutes(-42),now)=="42 мин назад","age from start");
        var legacy=Run.Parse("recovery_x.log",now,now,"[REMA] Полный сбор.");
        Check(legacy.Recovery && !legacy.Full,"legacy text in recovery log");
        var files=Journal.Recent(new[]{"collect_2026-10-10_12-00-00.log","recovery_2026-10-10_15-00-00_000001.log",
            "recovery_2026-10-10_14-00-00_000002.log","recovery_not_a_log.log"}.Select(x=>new FileInfo(x)),1,data);
        Check(data.HasMore && files.Count==2 && files[0].Name.StartsWith("recovery_") && files[1].Name.StartsWith("collect_"),"recent full in long recovery history");
        for(int i=1;i<=8;i++) {
            var start=now.AddHours(-2-2*i);
            data.Runs.Add(Run.Parse("collect_x.log",start,start.AddMinutes(10),@"[REMA] Полный сбор.
[ru09/БД] {'inserted': 1, 'updated': 15}
[ru09] 456.6 сек. Статусы: {'найдено': "+(1456+i*31)+@"}
[avito/БД] {'inserted': 1, 'updated': 41}
[avito] 300.0 сек. Статусы: {'найдено': "+(26+i*7)+@"}
Результат: ru09=0, avito=0"));
        }
        var app=Application.Current;
        var mode=app.ShutdownMode;
        app.ShutdownMode=ShutdownMode.OnExplicitShutdown;
        var win=new MainWindow{data=data,Content=null};
        for(int i=0;i<3;i++) {
            win.statSite=win.statMetric=i;
            win.Go("stats");
            Layout(win.host,i==0?1230:1010,784);
            if(folder!=null)Render(win.host,Path.Combine(folder,"statistics-"+i+".png"));
        }
        win.Close();
        app.ShutdownMode=mode;
    }
    static void MakeIcon(string folder) {
        var b=Brand();Layout(b,40,40);
        var bmp=new RenderTargetBitmap(120,120,288,288,PixelFormats.Pbgra32);
        bmp.Render(b);
        var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bmp));
        var m=new MemoryStream();encoder.Save(m);
        using(var file=new BinaryWriter(File.Create(Path.Combine(folder,"app.ico")))) {
            file.Write((short)0);file.Write((short)1);file.Write((short)1);
            file.Write((byte)120);file.Write((byte)120);file.Write((short)0);file.Write((short)1);file.Write((short)32);
            file.Write((int)m.Length);file.Write(22);file.Write(m.ToArray());
        }
    }
    [STAThread] static int Main(string[] args) {
        try {
            var app=new Application();
            System.Threading.SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext());
            MakeIcon(args[0]);
            var now=Paths.Now;
            var test=Run.Parse("collect_x.log",now,now,@"[REMA] Полный сбор.
REMA — ru09 — both — both
[ru09/БД] {'inserted': 3, 'updated': 16, 'prices': 4, 'deactivated': 0, 'skipped': 0, 'errors': 0}
[ru09] 6.5 сек. Статусы: {'найдено': 19}
[avito] commercial/sale: Авито ограничил частоту запросов (HTTP 429).
[avito] 1.2 сек. Статусы: {}
Результат: ru09=0, avito=3");
            Check(test.Total==19 && test.Added==3 && test.Updated==16 && test.Prices==4 && test.Bad && test.Sites[1].Note.Contains("429"),"run parsing");
            Check(!test.Sites[0].Bad && !test.Sites[2].Started,"status mapping");
            var paused=Run.Parse("collect_x.log",now,now,@"[avito/пауза] Пауза для Авито. Осталось 60 сек.
Результат: avito=0");
            Check(!paused.Bad && paused.State=="С паузами" && paused.Sites[1].State=="Пауза" &&
                  paused.Sites[1].Note.Contains("60 сек") && !Run.IsProblem("[avito/пауза] Пауза для Авито."),"planned pause");
            var alert=Run.Parse("collect_x.log",now,now,@"[ru09/качество] Внимание: Земля/sale price
Результат: ru09=0");
            Check(!alert.Bad && alert.State=="Проверить" && alert.Sites[0].Note.Contains("price"),"quality warning");
            var plan=Schedule.Parse("[Служба] Пауза между циклами — 120 мин.\n[Служба] Следующий сбор в 2030-01-03 15:10:27 (Томск).\n[cian] Вход подтверждён в рабочем профиле службы.");
            Check(plan.Next.Value.Hour==15 && plan.Cian!="" && plan.Minutes==120,"schedule");
            Check(!Schedule.Parse("[Служба] Следующий сбор в 2030-01-03 15:10:27 (Томск).\n[Служба] 2030-01-03 15:10:27 Томск. Начинаю полный сбор.").Next.HasValue,"stale schedule");
            Check(!Paths.Clean("password=private").Contains("private"),"redaction");
            Check(ManualOptions(0,0,0,0,0,false,"test").Contains("--no-db"),"test must not write database");
            Check(!ManualOptions(1,1,1,1,1,true,"test").Contains("--no-db"),"real collect flags");
            var command=Server.Command("trial",1,2,1,2,3);
            Check(command["source"]=="ru09" && command["pages"]=="5" && command["limit"]=="all" &&
                command["operation"]=="rent" && command["kind"]=="commercial","server parameters");
            Check(Server.Command("full").Count==2,"full has no overrides");
            var remote=Run.Parse("server_x.log",now,now,"Результат: ru09=0");
            Check(remote.Remote && remote.Manual && remote.Complete,"server log");
            var conflict=Run.Parse("server_x.log",now,now,"[REMA] Уже идёт сбор ru09. Повторный запуск пропущен.");
            Check(conflict.Occupied && conflict.Bad && conflict.Complete && conflict.Sites[0].Code==8,"busy source");
            var idle=new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<ServerState>(
                "{\"version\":1,\"phase\":\"idle\",\"due\":\"2030-01-03T22:56:27+07:00\",\"ticket\":\"12345678901234567890123456789012\"}");
            Check(idle.Idle && !idle.Busy && idle.NextTime?.Hour==22,"ready state");
            CheckStatistics(now,args.Length>1?args[0]:null);
            Console.WriteLine("Logic tests OK");
            if(args.Length<2)return 0;
            if(args[1]=="statistics")return 0;
            if(args[1]=="live") {
                var testCmd=Command("rema.bat","--help");
                testCmd.CreateNoWindow=true;
                testCmd.RedirectStandardOutput=true;
                testCmd.RedirectStandardError=true;
                using(var cmd=Process.Start(testCmd)) {
                    var output=cmd.StandardOutput.ReadToEnd();
                    cmd.WaitForExit();
                    Console.WriteLine("Parser entry code "+cmd.ExitCode);
                    Check(cmd.ExitCode==0 && output.Contains("--source") && output.Contains("--no-db"),"check parser help");
                }
                var real=new MainWindow{ShowInTaskbar=false,ShowActivated=false,Opacity=0};
                var elapsed=Stopwatch.StartNew();
                var heartbeat=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(350)};
                bool ready=false;
                heartbeat.Tick+=(s,e)=>{
                    if(!ready && real.data.Latest!=null) {
                        ready=true;
                        Console.WriteLine("Dashboard ready in "+elapsed.ElapsedMilliseconds+" ms");
                    }
                    if((ready && real.status!="Проверяем") || elapsed.Elapsed.TotalSeconds>55) {
                        heartbeat.Stop();
                        Console.WriteLine("Service="+real.status+" Next="+real.data.Plan.Next+" Logs="+real.data.Runs.Count);
                        Render(real.host,Path.Combine(args[0],"observed.png"));
                        real.Close();
                    }
                };
                heartbeat.Start();
                app.Run(real);
                Check(ready && real.status=="Работает" && real.data.Plan.Readable,"Live service check");
                return 0;
            }
            var win=new MainWindow();
            var clock=Stopwatch.StartNew();
            win.data=win.journal.Load(24);
            Console.WriteLine($"Read {win.data.Runs.Count} logs in {clock.ElapsedMilliseconds} ms");
            Check(win.data.Latest!=null,"missing logs");
            Console.WriteLine("Latest: {0}, added {1}, updated {2}",win.data.Latest.Total,win.data.Latest.Added,win.data.Latest.Updated);
            win.status="Работает";
            win.Content=null;
            foreach(string page in new[]{"home","history","report","access","new","log","narrow","service","local","full","service-small"}) {
                win.destination=page=="local"?2:page=="full"?1:0;
                if(page=="local"||page=="full"){win.route="new";win.Draw(false);}
                else win.Go(page=="narrow"?"home":page=="service-small"?"service":page,win.data.Latest);
                int width=page=="narrow"?1010:1230;
                int height=page=="narrow"?660:784;
                if(page=="service-small"){width=1010;height=630;}
                Layout(win.host,width,height);
                if(page=="log"){
                    var frame=new DispatcherFrame();
                    var t=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(850)};
                    t.Tick+=(s,e)=>{t.Stop();frame.Continue=false;}; t.Start();Dispatcher.PushFrame(frame);
                    Layout(win.host,width,height);
                }
                Render(win.host,Path.Combine(args[0],page+".png"));
            }
            Console.WriteLine("Views OK");
            return 0;
        }catch(Exception e){Console.WriteLine(e);return 1;}
    }
}
}

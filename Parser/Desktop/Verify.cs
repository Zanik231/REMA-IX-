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
            Console.WriteLine("Logic tests OK");
            if(args.Length<2)return 0;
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

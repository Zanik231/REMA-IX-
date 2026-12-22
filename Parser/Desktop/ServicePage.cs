using System;
using System.IO;
using System.ComponentModel;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using static Rema.Desktop.Ui;

namespace Rema.Desktop {
internal sealed partial class MainWindow {
    bool sending,serverError;
    string serverMessage="";
    int messageNumber;
    bool ServerView=>route=="home" || route=="new" || route=="service";
    bool CanSend=>!sending && status=="Работает" && data.Service?.Idle==true;
    string Unavailable() {
        if(sending)return "Ожидаем ответ сервера…";
        if(status=="Проверяем")return "Проверяем состояние службы Windows. Первое подключение может занять около 30 секунд.";
        if(status=="Остановлена")return "Служба остановлена. Запустите её в разделе «Служба».";
        if(status!="Работает")return "Управление недоступно. Проверьте подключение и права на сервере.";
        if(data.Service==null)return "Служба ещё не готова или нет доступа к её папке управления.";
        if(data.Service.Busy)return "На сервере уже идёт сбор. Управление станет доступно после завершения.";
        return "Служба готовится к остановке. Если команда отменена, управление вернётся в течение минуты.";
    }
    void ServerReport(StackPanel p) {
        var state=data.Service;
        if(state==null || string.IsNullOrEmpty(state.log))return;
        var run=data.ServerRun;
        var row=GridOf("* a a a");
        var caption=state.mode=="trial"?"Проба на сервере":state.mode=="write"?"Выборочный сбор на сервере":
                    state.mode=="recovery"?"Повторный сбор площадок":state.mode=="full"?"Полный сбор по команде":"Сбор по расписанию";
        var desc=row.Put(Stack());
        desc.Put(Txt(caption,15,Ink,true));
        if(run!=null) {
            var when=Paths.Day(run.Start)+", "+run.TimeRange;
            desc.Put(Txt(when+"   ·   Обработано "+Paths.N(run.Total),13,Muted).Gap(0,4));
        }
        row.Put(Txt(state.Result,14,state.Busy?"#2359BB":state.code==0?Teal:"#B14A22",true).Gap(10,0,20),1);
        if(run!=null) {
            if(state.mode=="trial" && state.code==0 && run.Remote) {
                var stamp=Path.GetFileNameWithoutExtension(run.Path).Substring("server_".Length);
                row.Put(Btn("Выгрузка",()=>OpenFolder(Path.Combine("exports","desktop",stamp)),"\uE8B7",false,true).Gap(0,0,9),2);
            }
            row.Put(Btn("Журнал",()=>Go("log",run),"\uE8A5",false,true),3);
        }
        p.Put(Box(row,White,11,16,Line).Gap(0,14));
    }
    void ServicePage(StackPanel p) {
        ServiceCard(p);
        var panel=Stack();
        var title=panel.Put(GridOf("* a"));
        title.Put(Txt("Управление службой",18,Ink,true));
        title.Put(Txt(Paths.Server,13,Muted,true),1);
        var stopped=status=="Остановлена";
        var text=stopped?"При запуске сохранится ближайшее время по расписанию. Если оно прошло, сразу начнётся полный сбор.":
            CanSend?"Остановка приостановит автоматический сбор. При перезапуске служба сохранит время следующего сбора.":Unavailable();
        panel.Put(Para(text).Gap(0,7,0,16));
        var buttons=panel.Put(Stack(true));
        buttons.Put(Btn("Запустить",()=>ChangeService("start"),"\uE768",stopped)).IsEnabled=!sending && stopped;
        buttons.Put(Btn("Остановить",()=>ChangeService("stop"),"\uE71A").Gap(10)).IsEnabled=CanSend;
        buttons.Put(Btn("Перезапустить",()=>ChangeService("restart"),"\uE72C").Gap(10)).IsEnabled=CanSend;
        buttons.Put(Btn("Журнал службы",()=>OpenText(Path.Combine(Paths.Service,"logs","REMAParser.out.log")),"\uE8A5",false,true).Gap(12));
        p.Put(Box(panel,White,12,21,Line).Gap(0,17));
        var run=Stack();
        run.Put(Txt("Внеплановый сбор",18,Ink,true));
        run.Put(Para("Полный сбор пройдёт по всем площадкам с записью в базу. Пауза до следующего запуска начнётся после его завершения. Выборочный сбор сохранит расписание.").Gap(0,7,0,16));
        var actions=run.Put(Stack(true));
        actions.Put(Btn("Полный сбор сейчас",FullCollection,"\uE768",true)).IsEnabled=CanSend;
        actions.Put(Btn("Выбрать параметры",()=>Go("new"),"\uE713").Gap(12));
        p.Put(Box(run,White,12,21,Line).Gap(0,14));
        ServerReport(p);
    }
    bool Confirm(string title,string text)=>MessageBox.Show(this,text+"\n\nСервер "+Paths.Server,title,
        MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)==MessageBoxResult.Yes;
    void FullCollection() {
        if(!CanSend)return;
        if(job!=null){note("Сначала дождитесь окончания локального сбора.");return;}
        var state=data.Service;
        if(!Confirm("Полный сбор сейчас","Запустить полный сбор ru09, Авито и Циана с записью в рабочую базу и медиаархив? Следующий автоматический запуск отсчитывается от окончания этого сбора."))return;
        RunServer(state,Server.Command("full"));
    }
    void ChangeService(string action) {
        var shown=data.Service;
        string title=action=="start"?"Запустить службу":action=="stop"?"Остановить службу":"Перезапустить службу";
        string text=action=="stop"?"Остановить REMAParser? Автоматический сбор прекратится до запуска службы.":
            title+" REMAParser? Если время следующего сбора прошло, сразу начнётся полный сбор с записью в базу.";
        if(Confirm(title,text)) {
            var message=action=="start"?"Запускаем службу…":action=="stop"?"Останавливаем службу…":"Перезапускаем службу…";
            ExecuteServer(message,()=>Server.Change(controller,shown,action));
        }
    }
    void RunServer(ServerState shown,Dictionary<string,string> request) {
        ExecuteServer("Ждём подтверждения запуска от службы…",()=>{
            var result=Server.Send(controller,shown,request);
            return result.Busy?"Служба приняла команду. Сбор продолжится на сервере, даже если закрыть приложение.":
                "Ответ службы — "+result.Result.ToLowerInvariant()+".";
        });
    }
    async void ExecuteServer(string progress, Func<string> execute) {
        if(sending)return;
        int n=++messageNumber;
        sending=true;serverError=false;serverMessage=progress;
        Go("service");
        try {
            serverMessage=await Task.Run(execute);
        } catch(Exception error) {
            serverError=true;
            var cause=error.GetBaseException();
            if(error is ServerError)serverMessage=error.Message;
            else if(cause is UnauthorizedAccessException || (cause as Win32Exception)?.NativeErrorCode==5)
                serverMessage="Недостаточно прав для управления REMAParser. Проверьте доступ Windows к службе и её папке.";
            else serverMessage="Не удалось подтвердить команду. Проверьте состояние службы и журнал перед повторной попыткой.";
        }
        try {
            status=await Task.Run(()=>Server.Status(controller));
        } catch { status="Нет связи"; }
        sending=false;
        if(ServerView)Draw();
        Refresh();
        await Task.Delay(serverError?30000:12000);
        if(n==messageNumber && IsLoaded){serverMessage="";if(ServerView && !FormOpen())Draw();}
    }
}
}

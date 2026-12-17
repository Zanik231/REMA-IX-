using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Diagnostics;
using System.Collections.Generic;
using System.ServiceProcess;
using System.Web.Script.Serialization;

namespace Rema.Desktop {
internal sealed class ServerState {
    public int version {get;set;}
    public string phase {get;set;}
    public string ticket {get;set;}
    public string id {get;set;}
    public string log {get;set;}
    public string mode {get;set;}
    public string due {get;set;}
    public DateTime? NextTime => DateTimeOffset.TryParse(due,out var parsed)?Paths.Tomsk(parsed.UtcDateTime):(DateTime?)null;
    public int? code {get;set;}
    public bool Idle => phase=="idle" && Regex.IsMatch(ticket??"","^[0-9a-f]{32}$");
    public bool Busy => phase=="manual" || phase=="full";
    public bool Manual => mode=="write" || mode=="trial";
    public string Result => Busy?"Идёт сбор":code==0?"Завершён":code==8?"Площадка занята":
        code==130?"Сбор прерван":code.HasValue?"Завершён с ошибками":"Ожидание";
    public static ServerState Read() {
        try {
            var json=Paths.Read(Path.Combine(Server.Directory,"state.json"),8192);
            var state=new JavaScriptSerializer().Deserialize<ServerState>(json);
            if(state!=null && state.version==1 && (state.Idle || state.Busy || state.phase=="hold")) return state;
        } catch(Exception e) when(e is IOException || e is UnauthorizedAccessException || e is ArgumentException ||
                                    e is InvalidOperationException || e is FormatException || e is OverflowException) {}
        return null;
    }
}
internal sealed class ServerError:Exception {
    public ServerError(string message):base(message){}
}
internal static class Server {
    public static readonly string Directory=Path.Combine(Paths.Service,"logs","desktop");
    public static Dictionary<string,string> Command(string mode,int site=0,int deal=0,int kind=0,int pages=0,int size=0) {
        var item=new Dictionary<string,string>{{"mode",mode},{"id",Guid.NewGuid().ToString("N")}};
        if(mode=="write" || mode=="trial") {
            item["source"]=new[]{"all","ru09","avito","cian"}[site];
            item["operation"]=new[]{"both","sale","rent"}[deal];
            item["kind"]=new[]{"both","commercial","land"}[kind];
            item["pages"]=new[]{"1","3","5","10"}[pages];
            item["limit"]=new[]{"1","5","20","all"}[size];
        } else if(mode!="full" && mode!="hold") throw new ArgumentException("mode");
        return item;
    }
    public static string Status(ServiceController controller) {
        lock(controller) {
            controller.Refresh();
            switch(controller.Status) {
                case ServiceControllerStatus.Running:return "Работает";
                case ServiceControllerStatus.Stopped:return "Остановлена";
                case ServiceControllerStatus.Paused:return "Приостановлена";
                default:return "Меняет состояние";
            }
        }
    }
    static void CheckIdle(ServerState current, ServerState shown) {
        if(current==null || shown==null)throw new ServerError("Нет доступа к состоянию службы. Обновите данные и проверьте права на сервере.");
        if(!current.Idle || current.ticket!=shown.ticket)
            throw new ServerError("Состояние службы изменилось. Обновите данные перед повторным запуском.");
    }
    public static ServerState Send(ServiceController controller,ServerState shown,Dictionary<string,string> command) {
        lock(controller) {
            if(Status(controller)!="Работает")throw new ServerError("Сначала запустите службу в разделе «Служба».");
            CheckIdle(ServerState.Read(),shown);
            command["ticket"]=shown.ticket;
            var file=Path.Combine(Directory,"request.json");
            var temp=Path.Combine(Directory,command["id"]+".tmp");
            try {
                File.WriteAllText(temp,new JavaScriptSerializer().Serialize(command),new UTF8Encoding(false));
                File.Move(temp,file);
            } catch(IOException) when(File.Exists(file)) {
                throw new ServerError("Служба уже обрабатывает команду. Дождитесь обновления статуса.");
            } finally {
                try {File.Delete(temp);} catch(IOException){} catch(UnauthorizedAccessException){}
            }
            var elapsed=Stopwatch.StartNew();
            while(elapsed.Elapsed.TotalSeconds<18) {
                Thread.Sleep(250);
                var state=ServerState.Read();
                if(state==null)continue;
                if(state.id==command["id"] && (command["mode"]=="hold"?state.phase=="hold":state.mode==command["mode"]))
                    return state;
                if(state.ticket!=shown.ticket)break;
            }
            throw new ServerError("Нет подтверждения от службы. Проверьте раздел «Служба» и журнал перед повторной отправкой.");
        }
    }
    public static string Change(ServiceController controller,ServerState shown,string action) {
        if(action!="start" && action!="restart" && action!="stop")throw new ArgumentException("action");
        lock(controller) {
            var status=Status(controller);
            if(action!="start") {
                if(status!="Работает")throw new ServerError("Служба уже меняет состояние или остановлена.");
                if(controller.DependentServices.Length!=0)throw new ServerError("У службы есть зависимые службы. Проверьте их на сервере.");
                Send(controller,shown,Command("hold"));
                controller.Stop();
                controller.WaitForStatus(ServiceControllerStatus.Stopped,TimeSpan.FromSeconds(195));
                if(action=="stop")return "Служба остановлена. Автоматический сбор приостановлен.";
            } else if(status!="Остановлена")throw new ServerError("Служба уже запущена или меняет состояние.");
            controller.Start();
            controller.WaitForStatus(ServiceControllerStatus.Running,TimeSpan.FromSeconds(60));
            var elapsed=Stopwatch.StartNew();
            while(elapsed.Elapsed.TotalSeconds<55) {
                Thread.Sleep(500);
                var state=ServerState.Read();
                if(state!=null && ((state.Idle && state.ticket!=shown?.ticket) ||
                   (state.Busy && !string.IsNullOrEmpty(state.log) && state.log!=shown?.log)))
                    return action=="start"?"Служба запущена.":"Служба перезапущена.";
                if(Status(controller)=="Остановлена")throw new ServerError("Служба остановилась при запуске. Проверьте журнал службы.");
            }
            throw new ServerError("Windows запустила службу. Подтверждение готовности парсера ещё не получено.");
        }
    }
}
}

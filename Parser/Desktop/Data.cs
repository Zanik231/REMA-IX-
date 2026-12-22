using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Globalization;
using System.Linq;
using System.Collections.Generic;

namespace Rema.Desktop {
internal static class Paths {
    internal const string Server = "WIN-APT0GVM5S60";
    internal static readonly bool Local = string.Equals(Environment.MachineName,Server,StringComparison.OrdinalIgnoreCase);
    internal static readonly string Root = Local ? @"C:\SharedFiles\REMA\Parser" : @"\\win-apt0gvm5s60\SharedFiles\REMA\Parser";
    internal static readonly string Service = Local ? @"C:\Program Files\REMAParser" : @"\\win-apt0gvm5s60\C$\Program Files\REMAParser";
    internal static readonly string Logs = Path.Combine(Root,"logs");
    internal static DateTime Tomsk(DateTime utc) => DateTime.SpecifyKind(utc.ToUniversalTime().AddHours(7), DateTimeKind.Unspecified);
    internal static DateTime Now => Tomsk(DateTime.UtcNow);
    internal static string Duration(double seconds) {
        var t = TimeSpan.FromSeconds(Math.Max(0, Math.Round(seconds)));
        return t.TotalHours >= 1 ? $"{(int)t.TotalHours} ч {t.Minutes} мин" :
               t.Minutes > 0 ? $"{t.Minutes} мин {t.Seconds} с" : $"{t.Seconds} с";
    }
    internal static string N(int n) => n.ToString("N0", CultureInfo.GetCultureInfo("ru-RU"));
    internal static string Day(DateTime t) => t.Date == Now.Date ? "Сегодня" :
        t.Date == Now.Date.AddDays(-1) ? "Вчера" : t.ToString("dd MMMM",CultureInfo.GetCultureInfo("ru-RU"));
    internal static string Read(string path, int maxBytes = 4*1024*1024) {
        using(var f = new FileStream(path,FileMode.Open,FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
            bool cut = f.Length > maxBytes;
            if(cut) f.Seek(-maxBytes,SeekOrigin.End);
            using(var sr = new StreamReader(f, Encoding.UTF8,true,65536)) {
                if(cut) sr.ReadLine();
                return sr.ReadToEnd();
            }
        }
    }
    internal static string Clean(string line) {
        if (Regex.IsMatch(line,@"(?i)password|пароль|secret|token[=:]|authorization:|cookie[s]?\s*[=:]|api[_-]?key|postgres(ql)?://|^\[БД\].+@"))
            return "[Скрыта строка с конфиденциальными данными]";
        return Regex.Replace(line,@"(https?://[^?\s]+)\?\S+", "$1");
    }
}
internal sealed class Source {
    public readonly string Id, Title;
    public int? Code, Count;
    public int Added, Updated, Prices, Deactivated, Failed, Skipped, MediaErrors, Progress, Deferred, Resumed;
    public bool Db, Started, Finished;
    public string Problem = "", Pause = "", Quality = "", Network = "", SkipReasons = "";
    public double Seconds;
    public Source(string id,string title) { Id=id; Title=title; }
    public bool Bad => Code.GetValueOrDefault()!=0 || Failed>0 || MediaErrors>0 || (Finished && !Code.HasValue && Problem!="");
    public int Total => Count ?? (Db ? Added+Updated+Skipped+Failed : Progress);
    public bool Wrote => Db && (Added>0 || Updated>0 || Deactivated>0);
    public double? Rate => Count>0 && Seconds>0 && !double.IsInfinity(Seconds) ? 60.0*Count.Value/Seconds : (double?)null;
    public string RateText => Rate.HasValue ? (Rate.Value<0.05?"<0,1":Rate.Value.ToString("N1",CultureInfo.GetCultureInfo("ru-RU"))) : "—";
    public string State => Bad ? (Total>0 ? "Частично" : "Ошибка") :
        Pause!="" ? "Пауза" : Quality!="" ? "Проверить" :
        Finished ? "Успешно" : Started ? "В процессе" : "Нет данных";
    public string Note {
        get {
            if(Network!="") return Network;
            if(!Bad) return (Pause+" "+Quality).Trim();
            if(Problem!="") return Problem;
            if(Failed>0) return $"Ошибок записи в базу — {Failed}";
            if(MediaErrors>0) return $"Ошибок сохранения медиа — {MediaErrors}";
            return "Код " + Code + ". Подробности в журнале сбора.";
        }
    }
    public string Skips {
        get {
            var reasons=new List<string>();
            if(Deferred>0)reasons.Add("Недавно проверено — "+Paths.N(Deferred));
            if(Resumed>0)reasons.Add("Сохранено в прошлом проходе — "+Paths.N(Resumed));
            if(SkipReasons!="")reasons.Add(SkipReasons);
            else if(Skipped>0)reasons.Add("БД пропустила записей — "+Paths.N(Skipped));
            return string.Join("   ·   ",reasons);
        }
    }
}
internal sealed class Run {
    public readonly Source[] Sites = {new Source("ru09","ru09"),new Source("avito","Авито"),new Source("cian","Циан")};
    public string Path, Result="", Stage="";
    public DateTime Start, End;
    public long Length;
    public bool Full, Manual, Active, Remote, Occupied, Recovery;
    public bool Complete => Result!="";
    public bool Bad => Sites.Any(s=>s.Bad) || Regex.IsMatch(Result,@"=\s*[1-9]");
    public string State => Occupied ? "Пропущен" : Active ? "Идёт сбор" : !Complete ? "Не завершён" :
        Bad ? "Есть ошибки" : Sites.Any(s=>s.Quality!="") ? "Проверить" : Sites.Any(s=>s.Pause!="") ? "С паузами" : "Успешно";
    public int Total => Sites.Sum(x=>x.Total);
    public int Added => Sites.Sum(x=>x.Added);
    public int Updated => Sites.Sum(x=>x.Updated);
    public int Prices => Sites.Sum(x=>x.Prices);
    public bool Db => Sites.Any(x=>x.Db);
    public string TimeRange => Start.ToString("HH:mm") + (Active?" — сейчас":Complete?" — "+End.ToString("HH:mm"):"");
    public string Label => Start.ToString("dd.MM.yyyy   HH:mm") + (Recovery?"   ·   Повтор":Remote?"   ·   На сервере":Manual?"   ·   Локальный":"") + "   ·   " + State;
    static readonly Regex Entry = new Regex(@"^\[(ru09|avito|cian)(/[^\]]+)?\]\s*(.*)", RegexOptions.Compiled);
    static readonly Regex Pair = new Regex(@"['""]([^'""]+)['""]:\s*(\d+)", RegexOptions.Compiled);
    static readonly Regex Timing = new Regex(@"^(\d+(?:\.\d+)?) сек\. Статусы:", RegexOptions.Compiled);
    static readonly Regex Deferred = new Regex(@"^(?:Недавно проверено, без повторного запроса|Пропущено уже сохранённых карточек): (\d+)");
    static readonly Regex Issue = new Regex(@"ошибк|отклон|огранич|капч|captcha|проверку доступа|ручную проверку|не (распознан|загрузил|дождал|подтверж|удалос|открыл|удалось|найден)|для гостей|таймаут|замены архива|остановлен|пауза для|HTTP [45]\d\d|требуют входа|прерван", RegexOptions.Compiled|RegexOptions.IgnoreCase);
    public static bool IsProblem(string line) => !line.Contains("/пауза]") && (line.StartsWith("[REMA] Уже идёт сбор ") || line.Contains("/сеть]") ||
        Issue.IsMatch(line) && !Regex.IsMatch(line,@"ошибок[: ]+0\.?$",RegexOptions.IgnoreCase));
    public static Run Parse(string path, DateTime start, DateTime end, string data) =>
        Parse(path, start, end, new StringReader(data));
    public static Run Parse(string path, DateTime start, DateTime end, TextReader input) {
        var file=System.IO.Path.GetFileName(path);
        var run = new Run {Path=path, Start=start, End=end, Manual=file.StartsWith("manual_") || file.StartsWith("server_"), Remote=file.StartsWith("server_")};
        run.Recovery=file.StartsWith("recovery_");
        using(var lines=input) {
            string l;
            while((l=lines.ReadLine())!=null) {
                if(l.StartsWith("[REMA] Повтор площадок по расписанию.")) { run.Recovery=true;run.Full=false; }
                if(!run.Recovery && l.StartsWith("[REMA] Полный сбор.")) run.Full=true;
                if(l.StartsWith("[REMA] Уже идёт сбор ")) {
                    var site=run.Sites.FirstOrDefault(x=>l.Contains(" "+x.Id+"."));
                    run.Occupied=true;
                    run.Result=(site?.Id??"служба")+"=8";
                    if(site!=null)site.Problem="Площадка занята другим сбором. Повторный запуск пропущен.";
                }
                if(l.StartsWith("Результат:")) { run.Result=l.Substring(10).Trim(); continue; }
                if(l.StartsWith("REMA — ")) {
                    var p=l.Split('—');
                    var current=run.Sites.FirstOrDefault(x=>x.Id==p[1].Trim());
                    if(current!=null) { current.Started=true; run.Stage=current.Title; }
                }
                if(l.Length==0 || l[0]!='[') continue;
                var m=Entry.Match(l); if(!m.Success) continue;
                var s=run.Sites.First(x=>x.Id==m.Groups[1].Value);
                string sub=m.Groups[2].Value, body=m.Groups[3].Value;
                if(sub=="/сеть") { s.Network=Paths.Clean(body);continue; }
                if(sub=="/пропуски") { s.SkipReasons=Paths.Clean(body);continue; }
                if(sub=="/пауза") { s.Pause=Paths.Clean(body); continue; }
                if(sub=="/качество" && body.StartsWith("Внимание:")) { s.Quality=Paths.Clean(body); continue; }
                if(sub=="/БД" && body.StartsWith("{")) {
                    s.Db=true; s.Started=true;
                    foreach(Match pair in Pair.Matches(body)) {
                        int n; if(!int.TryParse(pair.Groups[2].Value,out n)) continue;
                        switch(pair.Groups[1].Value) {
                            case "inserted":s.Added=n;break;
                            case "updated":s.Updated=n;break;
                            case "deactivated":s.Deactivated=n;break;
                            case "prices":s.Prices=n;break;
                            case "errors":s.Failed=n;break;
                            case "skipped":s.Skipped=n;break;
                        }
                    }
                    continue;
                }
                if(sub=="/медиа" && body.StartsWith("обновлено")) {
                    var e=Regex.Match(body,@"ошибок (\d+)"); if(e.Success) int.TryParse(e.Groups[1].Value,out s.MediaErrors);
                    continue;
                }
                if(sub!="" && !sub.StartsWith("/commercial") && !sub.StartsWith("/land")) continue;
                var deferred=Deferred.Match(body);
                if(deferred.Success) {
                    if(body.StartsWith("Недавно"))int.TryParse(deferred.Groups[1].Value,out s.Deferred);
                    else int.TryParse(deferred.Groups[1].Value,out s.Resumed);
                    continue;
                }
                var timing=Timing.Match(body);
                if(timing.Success) {
                    s.Started=s.Finished=true;
                    double.TryParse(timing.Groups[1].Value,NumberStyles.Float,CultureInfo.InvariantCulture,out s.Seconds);
                    s.Count=0;
                    foreach(Match pair in Pair.Matches(body)) {
                        int n; if(int.TryParse(pair.Groups[2].Value,out n)) s.Count+=n;
                    }
                    continue;
                }
                if(body.StartsWith("Карточка ")) {
                    var progress=Regex.Match(body,@"^Карточка (\d+), ID ");
                    if(progress.Success) { int.TryParse(progress.Groups[1].Value,out s.Progress); continue; }
                }
                if(IsProblem(body)) {
                    string text=Regex.Replace(body,@"^(commercial|land)/(sale|rent):\s*","").Split('|')[0].Trim();
                    text=Regex.Replace(text,@"^(Авито|Циан):\s*","");
                    text=Regex.Replace(text,@"\s*(Проверьте доступ через меню|Обновите cookies|HTML сохранён в).*","");
                    if(text.Length>0) {
                        text=char.ToUpper(text[0])+text.Substring(1);
                        s.Problem=Paths.Clean(text.Length>240 ? text.Substring(0,237)+"…" : text);
                    }
                }
            }
        }
        foreach(var s in run.Sites) {
            var code=Regex.Match(run.Result,@"(?:^|,\s*)"+s.Id+@"=(\d+)");
            if(code.Success) { s.Code=int.Parse(code.Groups[1].Value); s.Started=s.Finished=true; }
        }
        return run;
    }
}
internal sealed class Schedule {
    public DateTime? Next, Start;
    public int Minutes;
    public bool Readable, Collecting;
    public string Avito="", Cian="";
    public static Schedule Parse(string text) {
        var info = new Schedule {Readable=true};
        foreach(string raw in text.Split('\n')) {
            string line=raw.TrimEnd();
            if(line.StartsWith("[Служба]")) {
                var m=Regex.Match(line,@"Пауза между циклами — (\d+) мин");
                if(m.Success) int.TryParse(m.Groups[1].Value,out info.Minutes);
                var t=Regex.Match(line,@"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d");
                DateTime stamp;
                if(t.Success && DateTime.TryParseExact(t.Value,"yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture,DateTimeStyles.None,out stamp)) {
                    if(line.Contains("Начинаю полный сбор") || line.Contains("Начинаю выборочный сбор") || line.Contains("Начинаю повтор")) {
                        info.Start=stamp;
                        if(line.Contains("полный сбор")){info.Next=null;info.Avito=info.Cian="";}
                        info.Collecting=true;
                    }
                    if(line.Contains("Следующий сбор в")) { info.Next=stamp; info.Collecting=false; }
                }
                if(line.Contains("Остановлена")) { info.Collecting=false; info.Next=null; }
            }
            if(line.StartsWith("Результат:")) {
                if(line.Contains("avito="))info.Avito="";
                if(line.Contains("cian="))info.Cian="";
            }
            if(line.StartsWith("[cian] Вход подтверждён в рабочем профиле службы")) info.Cian="Вход подтверждён";
            if(line.StartsWith("[avito] Выдача службы проверена")) {
                var n=Regex.Match(line,@"— (\d+)");
                info.Avito=n.Success ? n.Groups[1].Value+" ссылок в выдаче" : "Выдача открылась";
            }
            if(line.StartsWith("[avito] Карточка проверена")) info.Avito="Карточка доступна";
            if(line.Contains("Проверка службы не пройдена")) {
                if(line.StartsWith("[avito]")) info.Avito="Проверка не пройдена";
                if(line.StartsWith("[cian]")) info.Cian="Проверка не пройдена";
            }
            if(line.StartsWith("[avito]") && line.Contains("Сбор Авито остановлен")) info.Avito="Доступ ограничен";
        }
        return info;
    }
}
internal sealed class Snapshot {
    internal string Market="";
    public List<Run> Runs = new List<Run>();
    public Schedule Plan=new Schedule();
    public ServerState Service;
    public Run ServerRun => Runs.FirstOrDefault(x=>System.IO.Path.GetFileName(x.Path)==Service?.log);
    public string Error="";
    public bool HasMore;
    public DateTime Updated;
    public Run Latest => Runs.FirstOrDefault(x=>x.Full && !x.Manual) ?? Runs.FirstOrDefault(x=>!x.Recovery);
    public IEnumerable<Run> Attempts(int index) => Runs.Where(r=>r.Sites[index].Started &&
        (r.Full || r.Recovery || r.Occupied || r.Sites[index].Db));
    public Run LastWrite(int index) => Attempts(index).FirstOrDefault(r=>r.Sites[index].Wrote);
}
internal sealed class Journal {
    readonly Dictionary<string,Run> cache=new Dictionary<string,Run>();
    static readonly Regex Name=new Regex(@"^(?:collect|manual|server|recovery)_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:_\d+)?\.log$");
    internal static List<FileInfo> Recent(IEnumerable<FileInfo> entries,int limit,Snapshot snapshot) {
        var files=entries.Where(x=>Name.IsMatch(x.Name))
            .OrderByDescending(x=>Name.Match(x.Name).Groups[1].Value,StringComparer.Ordinal).ToList();
        var selected=files.Take(limit).ToList();
        // Частые повторы не должны вытеснять последний плановый запуск с главного экрана.
        var last=files.FirstOrDefault(x=>x.Name.StartsWith("collect_"));
        if(last!=null && !selected.Contains(last))selected.Add(last);
        snapshot.HasMore=files.Count>selected.Count;
        return selected;
    }
    public Snapshot Load(int limit) {
        var snapshot=new Snapshot {Updated=Paths.Now};
        try {
            var files=Recent(new DirectoryInfo(Paths.Logs).EnumerateFiles("*.log"),limit,snapshot);
            foreach(var file in files) {
                DateTime start;
                if(!DateTime.TryParseExact(Name.Match(file.Name).Groups[1].Value,"yyyy-MM-dd_HH-mm-ss",
                    CultureInfo.InvariantCulture,DateTimeStyles.None,out start)) continue;
                try {
                    var end=Paths.Tomsk(file.LastWriteTimeUtc); Run run;
                    if(!cache.TryGetValue(file.Name,out run) || run.Length!=file.Length || run.End!=end || !run.Complete) {
                        using(var stream=new FileStream(file.FullName,FileMode.Open,FileAccess.Read,
                                  FileShare.ReadWrite|FileShare.Delete,65536,FileOptions.SequentialScan))
                            run=Run.Parse(file.FullName,start,end,new StreamReader(stream,Encoding.UTF8,true,65536));
                        run.Length=file.Length; cache[file.Name]=run;
                    }
                    snapshot.Runs.Add(run);
                } catch(IOException) { snapshot.Error="Некоторые журналы недоступны."; }
            }
        } catch(Exception e) when(e is IOException || e is UnauthorizedAccessException) {
            snapshot.Error="Не удалось прочитать папку журналов. Проверьте подключение к серверу.";
        }
        try {
            var path=Path.Combine(Paths.Service,"logs","REMAParser.out.log");
            snapshot.Plan=Schedule.Parse(Paths.Read(path,1024*1024));
        } catch(Exception e) when(e is IOException || e is UnauthorizedAccessException) {}
        try {
            snapshot.Market=Paths.Read(Path.Combine(Paths.Logs,"market","summary.txt"),2048).Trim();
        } catch(Exception e) when(e is IOException || e is UnauthorizedAccessException) {}
        snapshot.Service=ServerState.Read();
        if(snapshot.Service?.NextTime!=null)snapshot.Plan.Next=snapshot.Service.NextTime;
        if(snapshot.Service?.phase=="full")snapshot.Plan.Next=null;
        var current=snapshot.ServerRun;
        foreach(var run in snapshot.Runs) {
            run.Active=!run.Complete && ((snapshot.Plan.Collecting && snapshot.Plan.Start.HasValue &&
                Math.Abs((run.Start-snapshot.Plan.Start.Value).TotalSeconds)<15) ||
                (Paths.Now-run.End).TotalSeconds<90);
            if(run==current) {
                var server=snapshot.Service;
                run.Active=server.Busy && !run.Complete;
                if(!run.Complete && server.code.HasValue && server.code.Value!=0)
                    run.Result="служба="+server.code.Value;
            }
        }
        return snapshot;
    }
}
}

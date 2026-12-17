using System;
using System.Windows;
using System.Reflection;
using System.Threading;
using System.Diagnostics;
using System.Runtime.InteropServices;
[assembly: AssemblyTitle("REMA Парсер")]
[assembly: AssemblyProduct("REMA")]
[assembly: AssemblyVersion("1.1.0.0")]
namespace Rema.Desktop {
internal static class Program {
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr handle, int command);
    [STAThread] static void Main() {
        bool first;
        using(var mutex=new Mutex(true,@"Local\REMA.Parser.Desktop.v1",out first)) {
            if(!first) {
                using(var current=Process.GetCurrentProcess()) foreach(var p in Process.GetProcessesByName(current.ProcessName)) {
                    if(p.SessionId==current.SessionId && p.Id!=current.Id && p.MainWindowHandle!=IntPtr.Zero) {
                        ShowWindow(p.MainWindowHandle,9);SetForegroundWindow(p.MainWindowHandle);break;
                    }
                }
                return;
            }
            try {
                var app=new Application();
                app.Run(new MainWindow());
            } catch(Exception e) {
                MessageBox.Show("Не удалось открыть приложение. Код ошибки — "+e.GetType().Name,"REMA Парсер",MessageBoxButton.OK,MessageBoxImage.Error);
            }
        }
    }
}
}

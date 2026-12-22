using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Collections.Generic;

namespace Rema.Desktop {
internal static class Ui {
    public const string Ink="#182743", Muted="#64738A", Teal="#007C70", Line="#E0E6EC", Paper="#F5F7FA", Navy="#12233B", Dim="#AEBFD2", White="#FFFFFF";
    static readonly Dictionary<string,SolidColorBrush> cache=new Dictionary<string,SolidColorBrush>();
    public static SolidColorBrush B(string hex) {
        SolidColorBrush value;
        if(!cache.TryGetValue(hex,out value)) {
            value=new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
            value.Freeze(); cache[hex]=value;
        }
        return value;
    }
    public static T Put<T>(this Panel p,T child,int column=0,int row=0) where T:UIElement {
        Grid.SetColumn(child,column); Grid.SetRow(child,row); p.Children.Add(child); return child;
    }
    public static T Gap<T>(this T v,double left=0,double top=0,double right=0,double bottom=0) where T:FrameworkElement {
        v.Margin=new Thickness(left,top,right,bottom); return v;
    }
    public static T Left<T>(this T v) where T:FrameworkElement {v.HorizontalAlignment=HorizontalAlignment.Left;return v;}
    public static T Right<T>(this T v) where T:FrameworkElement {v.HorizontalAlignment=HorizontalAlignment.Right;return v;}
    public static T Mid<T>(this T v) where T:FrameworkElement {v.VerticalAlignment=VerticalAlignment.Center;return v;}
    static GridLength Size(string s) {
        if(s=="a") return GridLength.Auto;
        if(s.EndsWith("*")) return new GridLength(s=="*"?1:double.Parse(s.TrimEnd('*'),System.Globalization.CultureInfo.InvariantCulture),GridUnitType.Star);
        return new GridLength(double.Parse(s),GridUnitType.Pixel);
    }
    public static Grid GridOf(string cols="*",string rows="*") {
        var grid=new Grid();
        foreach(var s in cols.Split(' ')) grid.ColumnDefinitions.Add(new ColumnDefinition{Width=Size(s)});
        foreach(var s in rows.Split(' ')) grid.RowDefinitions.Add(new RowDefinition{Height=Size(s)});
        return grid;
    }
    public static StackPanel Stack(bool horizontal=false) => new StackPanel{Orientation=horizontal?Orientation.Horizontal:Orientation.Vertical};
    public static TextBlock Txt(string text,double size=14,string color=Ink,bool bold=false) =>
        new TextBlock{Text=text,FontSize=size,Foreground=B(color),FontWeight=bold?FontWeights.SemiBold:FontWeights.Normal,
            TextTrimming=TextTrimming.CharacterEllipsis,VerticalAlignment=VerticalAlignment.Center};
    public static TextBlock Para(string text, double size=14,string color=Muted) {
        var t=Txt(text,size,color);t.TextWrapping=TextWrapping.Wrap;t.LineHeight=size*1.52;return t;
    }
    public static Border Box(UIElement content,string color=White,double radius=12,double padding=0,string stroke=null) =>
        new Border{Child=content,Background=B(color),CornerRadius=new CornerRadius(radius),Padding=new Thickness(padding),
            BorderBrush=stroke==null?null:B(stroke),BorderThickness=new Thickness(stroke==null?0:1)};
    public static Border Rule() => new Border{Height=1,Background=B(Line)};
    public static TextBlock Icon(string glyph, double size=16,string color=Muted) {
        var t=Txt(glyph,size,color);t.FontFamily=new FontFamily("Segoe MDL2 Assets");t.TextAlignment=TextAlignment.Center;
        t.TextTrimming=TextTrimming.None;return t;
    }
    static ControlTemplate template;
    public static Button Click(UIElement content,Action action,string bg=White,string hover="#EAF3F3",double radius=8,string border=null) {
        if(template==null) template=(ControlTemplate)XamlReader.Parse(
            @"<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' TargetType='Button'>
              <Border Name='edge' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}'
               Background='{TemplateBinding Background}' CornerRadius='{TemplateBinding Tag}' Padding='{TemplateBinding Padding}'>
               <ContentPresenter VerticalAlignment='Center' HorizontalAlignment='{TemplateBinding HorizontalContentAlignment}'/>
              </Border>
              <ControlTemplate.Triggers>
                <Trigger Property='IsPressed' Value='True'><Setter TargetName='edge' Property='Opacity' Value='0.7'/></Trigger>
                <Trigger Property='IsEnabled' Value='False'><Setter TargetName='edge' Property='Opacity' Value='0.5'/></Trigger>
              </ControlTemplate.Triggers></ControlTemplate>");
        var b=new Button{Content=content,Background=B(bg),Template=template,Cursor=Cursors.Hand,
            Tag=new CornerRadius(radius),Padding=new Thickness(0),BorderBrush=border==null?null:B(border),
            BorderThickness=new Thickness(border==null?0:1),HorizontalContentAlignment=HorizontalAlignment.Stretch};
        b.MouseEnter+=(s,e)=>b.Background=B(hover);
        b.MouseLeave+=(s,e)=>b.Background=B(bg);
        b.Click+=(s,e)=>action();
        return b;
    }
    public static Button Btn(string label,Action action,string icon=null,bool primary=false,bool link=false) {
        var c=primary?White:link?Teal:Ink;
        var row=Stack(true);
        if(icon!=null) row.Put(Icon(icon,15,c).Gap(0,0,label.Length>0?9:0));
        row.Put(Txt(label,13,c,true));
        var b=Click(row,action,primary?Teal:link?"Transparent":White,primary?"#00665C":"#E9F4F2",8,primary||link?null:Line);
        b.HorizontalContentAlignment=HorizontalAlignment.Center; b.Padding=new Thickness(link?7:14,0,link?7:14,0);
        b.Height=link?32:38;
        System.Windows.Automation.AutomationProperties.SetName(b,label);
        return b;
    }
    public static FrameworkElement Dot(string color,double size=7) => new Ellipse{Width=size,Height=size,Fill=B(color),VerticalAlignment=VerticalAlignment.Center};
    public static Border Badge(string text) {
        bool ok=text=="Успешно"||text=="Работает", red=text=="Ошибка"||text=="Остановлена",
            amber=text=="Есть ошибки"||text=="Частично"||text=="Не завершён"||text=="Пропущен"||
                  text=="Проверить"||text=="Пауза"||text=="С паузами", run=text=="Идёт сбор"||text=="В процессе";
        var fg=ok?"#087960":red?"#B8373E":amber?"#9C5C05":run?"#2359BB":Muted;
        var bg=ok?"#E2F6EE":red?"#FFECEE":amber?"#FFF2D9":run?"#E9F1FF":"#EEF2F6";
        var row=Stack(true);
        row.Put(Dot(fg,6).Gap(0,0,7)); row.Put(Txt(text,12,fg,true));
        var b=Box(row,bg,20).Left().Mid(); b.Padding=new Thickness(10,4,10,5); return b;
    }
    public static FrameworkElement Brand() {
        var g=GridOf();g.Width=g.Height=40;
        g.Put(new System.Windows.Shapes.Path{Data=Geometry.Parse("M5,15 L19,5 L33,15 L33,19 L19,10 L5,19 Z M7,22 L12,19 L12,32 L7,32 Z M16,16 L21,13 L21,32 L16,32 Z M25,18 L30,21 L30,32 L25,32 Z"),Fill=B(White)}.Gap(1,1));
        return Box(g,"#079888",11).Mid();
    }
    public static FrameworkElement Mark(Source s) {
        var g=GridOf(); g.Height=g.Width=36;
        if(s.Id=="avito") {
            var canvas=new Canvas{Width=34,Height=34};
            Action<int,int,int,string> circle=(x,y,n,c)=>{var d=Dot(c,n);Canvas.SetLeft(d,x);Canvas.SetTop(d,y);canvas.Children.Add(d);};
            circle(14,1,16,"#9567F6"); circle(2,13,14,"#00A8F5"); circle(23,19,10,"#00BE73"); circle(13,25,8,"#FA545B");
            g.Put(canvas);
        } else if(s.Id=="cian") {
            g.Put(Box(Icon("\uE80F",21,White),"#1673E6",10));
        } else {
            var t=Txt("09",17,White,true); t.HorizontalAlignment=HorizontalAlignment.Center;
            g.Put(Box(t,"#11796F",10));
        }
        return g.Mid();
    }
    public static FrameworkElement Spark(IEnumerable<int> entries,string color) {
        var a=entries.Reverse().ToArray();
        const int w=78,h=27;
        var canvas=new Canvas{Width=w+5,Height=h+6,Margin=new Thickness(0,2,0,0)};
        if(a.Length<2) return canvas;
        double low=a.Min(), delta=Math.Max(1,a.Max()-low);
        var points=new PointCollection();
        for(int i=0;i<a.Length;i++) points.Add(new Point(2+i*w/(a.Length-1.0),2+h*(1-(a[i]-low)/delta)));
        var area=new PointCollection(points){new Point(2+w,h+4),new Point(2,h+4)};
        canvas.Children.Add(new Polygon{Points=area,Fill=B(color),Opacity=0.09});
        canvas.Children.Add(new Polyline{Points=points,Stroke=B(color),StrokeThickness=1.8,StrokeLineJoin=PenLineJoin.Round});
        var dot=Dot(color,5);
        Canvas.SetLeft(dot,w-0.5);Canvas.SetTop(dot,points.Last().Y-2.5);
        canvas.Children.Add(dot);
        return canvas;
    }
    public static void Render(FrameworkElement v,string file) {
        var bmp=new RenderTargetBitmap((int)v.ActualWidth,(int)v.ActualHeight,96,96,PixelFormats.Pbgra32);
        bmp.Render(v);
        var enc=new PngBitmapEncoder(); enc.Frames.Add(BitmapFrame.Create(bmp));
        using(var stream=File.Create(file)) enc.Save(stream);
    }
}
}

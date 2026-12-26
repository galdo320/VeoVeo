import SwiftUI
import AppKit

// A standalone app has no asset catalog. Load the same reviewed artwork the
// recorder uses, including on Monterey and when launched from another folder.
@MainActor private enum WelcomeImages {
    static func load(_ name: String, type: String) -> NSImage? {
        guard let url=Bundle.main.url(forResource:name, withExtension:type),
              let image=NSImage(contentsOf:url), image.isValid else { return nil }
        return image
    }
    static let wordmark = load("Wordmark", type:"svg")
    static let backdrop = load("Photopatio", type:"jpg")
}

struct Home: View {
    @ObservedObject var recorder: Recorder
    let start: (Bool, TrialModel?)->Void
    let visit: (URL)->Void
    @State private var existing = false
    @State private var address = ""
    @StateObject private var finder = RecorderFinder()
    @State private var error = ""
    @State private var disclosure = false
    @AppStorage("lastRecorder") private var previous = ""
    private var disabled: Bool { recorder.starting || recorder.stopping }
    private let tint = Color(red:0.40,green:0.83,blue:0.99)
    private let secondary = Color.white.opacity(0.79)
    private func enter() {
        guard let url = recorderAddress(address) else {
            error = vv("Escribe la dirección completa de VeoVeo. Usa HTTPS fuera de tu red.",
                       "Enter the full VeoVeo address. Use HTTPS outside your network.")
            return
        }
        error = ""
        previous = url.absoluteString
        visit(url)
    }
    private func action(_ title:String, _ symbol:String, perform:@escaping ()->Void) -> some View {
        Button(action:perform) {
            Label(title,systemImage:symbol)
                .font(.system(size:15,weight:.semibold)).frame(maxWidth:.infinity,minHeight:31)
        }.buttonStyle(.borderedProminent).tint(Color(red:0.04,green:0.39,blue:0.89))
            .controlSize(.large).disabled(disabled)
    }
    private var primary: some View {
        VStack(alignment:.leading,spacing:14) {
            Picker(vv("Grabador","Recorder"),selection:$existing) {
                Text(vv("Esta Mac","This Mac")).tag(false)
                Text(vv("Otro grabador","Other recorder")).tag(true)
            }.pickerStyle(.segmented).controlSize(.large).labelsHidden().disabled(disabled)
            if existing {
                Text(vv("Conecta tu grabador","Connect your recorder")).font(.title2.weight(.semibold))
                HStack {
                    Text(finder.searching ? vv("Buscando en tu red…","Looking on your network…") :
                         finder.addresses.isEmpty ? vv("No encontramos grabadores","No recorders found") :
                         vv("En tu red","On your network")).font(.headline)
                    Spacer()
                    if finder.searching { ProgressView().controlSize(.small) }
                    else {
                        Button { finder.start() } label: { Image(systemName:"arrow.clockwise") }
                            .accessibilityLabel(vv("Buscar otra vez","Search again"))
                    }
                }
                ForEach(finder.addresses,id:\.self) { origin in
                    Button {
                        address=origin
                        error=""
                    } label: {
                        HStack {
                            Image(systemName:"externaldrive.connected.to.line.below").foregroundStyle(tint)
                            Text(origin.dropFirst(7)).fontWeight(.medium)
                            Spacer()
                            Image(systemName:address == origin ? "checkmark.circle.fill" : "circle")
                        }.padding(8).contentShape(Rectangle())
                    }.buttonStyle(.bordered)
                }
                Text(finder.unavailable ?
                    vv("Permite el acceso a la red local o escribe la dirección.","Allow local network access or enter the address.") :
                    vv("Elige el que reconoces o escribe su dirección. Para un NAS en casa basta su IP.",
                       "Choose a recorder you recognize or enter its address. At home, just its IP works."))
                    .foregroundStyle(secondary).fixedSize(horizontal:false,vertical:true)
                HStack {
                    Image(systemName:"link").foregroundStyle(tint)
                    TextField("https://…",text:$address)
                        .accessibilityLabel(vv("Dirección del grabador","Recorder address"))
                        .textFieldStyle(.plain).disableAutocorrection(true).onSubmit(enter)
                }.padding(13).background(.black.opacity(0.35),in:RoundedRectangle(cornerRadius:12))
                    .overlay(RoundedRectangle(cornerRadius:12).strokeBorder(.white.opacity(0.18)))
                if recorderAddress(address)?.scheme == "http" {
                    Text(vv("Esta conexión local no está cifrada. Usa HTTPS si está disponible.",
                            "This local connection is unencrypted. Use HTTPS if available."))
                        .font(.callout).foregroundStyle(.orange).fixedSize(horizontal:false,vertical:true)
                }
                if !error.isEmpty { Text(error).foregroundStyle(.orange) }
                action(vv("Conectar","Connect"),"arrow.right",perform:enter)
            } else {
                Text(vv("Tu Mac como grabador","Use your Mac as a recorder"))
                    .font(.system(size:23,weight:.semibold))
                Text(vv("Graba en esta Mac, mira tus cámaras en vivo y vuelve a cualquier momento guardado.",
                        "Save video on this Mac, watch live and go back to any recorded moment."))
                    .foregroundStyle(secondary).fixedSize(horizontal:false,vertical:true)
                VStack(alignment:.leading,spacing:9) {
                    Label(vv("Videos privados en tu disco","Private recordings on your drive"),systemImage:"internaldrive")
                    Label(vv("Descripciones de Gemma opcionales","Optional Gemma descriptions"),systemImage:"sparkles")
                }.font(.system(size:13,weight:.medium)).foregroundStyle(.white)
                action(disabled ? vv("Un momento…","One moment…") :
                    recorder.running ? vv("Volver al grabador","Return to recorder") :
                    vv("Abrir grabador","Open recorder"),"video.fill") { start(false,nil) }
                if !recorder.running {
                    Button {
                        disclosure = true
                    } label: {
                        Label(vv("Probar esta Mac con 4 cámaras","Test this Mac with 4 cameras"),systemImage:"speedometer")
                            .frame(maxWidth:.infinity,minHeight:26)
                    }.buttonStyle(.bordered).controlSize(.large).disabled(disabled)
                }
                if !recorder.message.isEmpty { Text(recorder.message).foregroundStyle(.orange) }
            }
        }
    }
    var body: some View {
        GeometryReader { geo in
            ZStack {
                Color(red:0.022,green:0.058,blue:0.116)
                if let image=WelcomeImages.backdrop {
                    Image(nsImage:image).resizable().scaledToFill()
                        .frame(width:geo.size.width,height:geo.size.height).clipped().accessibilityHidden(true)
                }
                LinearGradient(colors:[.black.opacity(0.11),Color(red:0.01,green:0.065,blue:0.12).opacity(0.94)],
                               startPoint:.top,endPoint:.bottom)
                LinearGradient(colors:[.black.opacity(0.54),.black.opacity(0.10),.black.opacity(0.35)],
                               startPoint:.leading,endPoint:.trailing)
                ScrollView {
                    HStack(alignment:.center,spacing:38) {
                        VStack(alignment:.leading,spacing:20) {
                            if let logo=WelcomeImages.wordmark {
                                Image(nsImage:logo).resizable().aspectRatio(4,contentMode:.fit)
                                    .frame(width:min(geo.size.width*0.24,234)).accessibilityLabel("VeoVeo")
                            } else {
                                Text("VeoVeo").font(.system(size:40,weight:.bold)).foregroundStyle(tint)
                            }
                            Text(vv("Todas tus cámaras.\nUna sola vista.","All your cameras.\nOne view."))
                                .font(.system(size:min(geo.size.width*0.041,47),weight:.bold,design:.rounded))
                                .lineSpacing(2).minimumScaleFactor(0.82)
                                .fixedSize(horizontal:false,vertical:true)
                            Button {
                                if let sample=Bundle.main.url(forResource:"VeoVeo-Demo",withExtension:"html") {
                                    visit(sample)
                                }
                            } label: {
                                Label(vv("Ver demostración","Explore demo"),systemImage:"play.circle.fill")
                                    .font(.system(size:14,weight:.semibold)).padding(.horizontal,8).frame(minHeight:30)
                            }.buttonStyle(.bordered).controlSize(.large).disabled(disabled)
                        }.frame(maxWidth:.infinity,alignment:.leading).shadow(color:.black.opacity(0.55),radius:6)
                        VStack(alignment:.leading,spacing:17) {
                            primary
                            Divider()
                            HStack(alignment:.top,spacing:9) {
                                Image(systemName:"lock.shield").foregroundStyle(tint)
                                Text(existing ?
                                    vv("Vincula esta pantalla con tu teléfono o entra con tu cuenta de VeoVeo.",
                                       "Link this screen with your phone or use your VeoVeo account.") :
                                    vv("Para seguir grabando, deja la Mac encendida y la tapa abierta. Puedes cerrar la ventana.",
                                       "Keep the Mac on with the lid open to record. You can close the window."))
                                    .font(.callout).foregroundStyle(secondary).fixedSize(horizontal:false,vertical:true)
                            }
                        }.padding(26).frame(width:min(geo.size.width*0.46,420))
                            .background(Color(red:0.02,green:0.046,blue:0.087).opacity(0.73),
                                        in:RoundedRectangle(cornerRadius:26,style:.continuous))
                            .surface().shadow(color:.black.opacity(0.28),radius:28,y:12)
                    }.padding(.horizontal,40).padding(.vertical,34)
                     .frame(maxWidth:1060).frame(maxWidth:.infinity,minHeight:geo.size.height)
                }
            }
        }.onAppear { address=previous }
        .onChange(of:existing) { if $0 { finder.start() } else { finder.stop() } }
        .onDisappear { finder.stop() }
        .alert(vv("¿Cómo funciona la prueba?","How does the test work?"),isPresented:$disclosure) {
            Button(vv("Cancelar","Cancel"),role:.cancel) {}
            Button(vv("Probar video y audio","Test video and audio")) { start(true,nil) }
            ForEach(TrialModel.allCases.filter { recorder.hasModel($0) },id:\.self) { model in
                Button(vv("Incluir Gemma ","Include Gemma ")+model.label) { start(true,model) }
            }
        } message: {
            Text(vv("Mantén visible la ventana. Usaremos cuatro señales de prueba a 1520p con audio silenciado. Si ya descargaste Gemma, puedes incluir una imagen de muestra. La prueba se borra al terminar y no usa tus cámaras.",
                    "Keep this window visible. We’ll use four 1520p test streams with muted audio. If Gemma is installed, you can include a sample image. The temporary test is removed afterward. Your cameras aren’t accessed."))
        }
    }
}

struct NewAccount: View {
    @ObservedObject var recorder: Recorder
    let back: ()->Void
    @State private var password = ""
    @State private var repeatPassword = ""
    @State private var busy = false
    @State private var configureAI = false
    var body: some View {
        VStack(alignment:.leading,spacing:17) {
            Image(systemName:"lock.shield.fill").font(.largeTitle).foregroundStyle(.cyan)
            Text(vv("Protege tus videos","Protect your recordings")).font(.title.weight(.semibold))
            Text(vv("Tu usuario de VeoVeo en esta Mac es admin. Crea una contraseña de al menos 12 caracteres. Luego podrás cambiar el nombre y guardar tu archivo de recuperación.",
                    "Your VeoVeo username on this Mac is admin. Create a password with at least 12 characters. You can then rename the account and save your recovery file."))
                .foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
            SecureField(vv("Nueva contraseña","New password"),text:$password)
            SecureField(vv("Repite la contraseña","Repeat password"),text:$repeatPassword)
            if !repeatPassword.isEmpty && repeatPassword != password {
                Text(vv("Las contraseñas no coinciden.","Passwords don’t match.")).foregroundStyle(.orange)
            }
            if !recorder.message.isEmpty { Text(recorder.message).foregroundStyle(.orange) }
            Divider()
            VStack(alignment:.leading, spacing:6) {
                Toggle(vv("Configurar Gemma después de crear la cuenta",
                          "Set up Gemma after creating my account"), isOn:$configureAI)
                    .toggleStyle(.checkbox).disabled(busy)
                Text(vv("Es opcional. Elige el modelo antes de descargarlo o hazlo más tarde en Ajustes → IA local. Las imágenes se analizan en esta Mac.",
                        "Optional. Choose a model before downloading, or set it up later in Settings → Local AI. This Mac analyzes your images locally."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false, vertical:true)
            }
            HStack {
                Button(vv("Volver","Back"),action:back).disabled(busy)
                Spacer()
                Button(vv("Crear cuenta","Create account")) {
                    busy=true
                    Task {
                        if await recorder.createAccount(password, configureAI:configureAI) {
                            password=""
                            repeatPassword=""
                        }
                        busy=false
                    }
                }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(busy || password.trimmingCharacters(in:.whitespacesAndNewlines).count<12 ||
                              password.count>256 || repeatPassword != password)
            }
        }.padding(30).frame(width:448).controlSize(.large).surface()
    }
}

// Same acquisition-time and TF contract as h7_lidar_mapping/core.py.
// No TF publication, robot commands, nearest-time fallback, or pre-deskew decimation.
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <diagnostic_msgs/msg/diagnostic_array.hpp>
#include <tf2_ros/buffer.h>
#include <tf2_ros/transform_listener.h>
#include <Eigen/Geometry>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <deque>
#include <limits>
#include <map>
#include <sstream>
#include <stdexcept>
#include <unordered_set>
#include <sys/resource.h>

using Cloud = sensor_msgs::msg::PointCloud2;
using Clock = std::chrono::steady_clock;
using Vec = Eigen::Vector3d;
using Pose = Eigen::Isometry3d;
using Quat = Eigen::Quaterniond;
static double mono() { return std::chrono::duration<double>(Clock::now().time_since_epoch()).count(); }
static int64_t ns(const builtin_interfaces::msg::Time &s) { return int64_t(s.sec)*1000000000LL+s.nanosec; }
static Pose pose(const geometry_msgs::msg::TransformStamped &t) {
  const auto &p=t.transform.translation; const auto &q=t.transform.rotation;
  Quat r(q.w,q.x,q.y,q.z);
  if (!r.coeffs().allFinite() || r.norm()<1e-12) throw std::runtime_error("Invalid TF quaternion");
  Pose m=Pose::Identity(); m.linear()=r.normalized().toRotationMatrix(); m.translation()=Vec(p.x,p.y,p.z); return m;
}
struct Point { float x,y,z,intensity; uint8_t tag,line; double timestamp; uint16_t sensor_id; };
struct Frame { int64_t stamp; Cloud::ConstSharedPtr msg; };
struct Cell {
  int64_t x,y,z; uint16_t id;
  bool operator==(const Cell &b) const {return x==b.x&&y==b.y&&z==b.z&&id==b.id;}
};
struct CellHash {
  size_t operator()(const Cell &c) const {
    size_t h=0;
    for(auto v:{c.x,c.y,c.z,int64_t(c.id)}) h^=std::hash<int64_t>{}(v)+0x9e3779b97f4a7c15ULL+(h<<6)+(h>>2);
    return h;
  }
};
template<class T> static T read(const uint8_t *p,bool big) {
  T value; uint8_t bytes[sizeof(T)]; const uint16_t one=1;
  const bool host_big=(*reinterpret_cast<const uint8_t*>(&one)==0);
  if(big!=host_big) std::reverse_copy(p,p+sizeof(T),bytes); else std::memcpy(bytes,p,sizeof(T));
  std::memcpy(&value,bytes,sizeof(T)); return value;
}
static double number(const uint8_t *p,uint8_t type,bool big) {
  switch(type) {
    case 1:return read<int8_t>(p,big);case 2:return read<uint8_t>(p,big);
    case 3:return read<int16_t>(p,big);case 4:return read<uint16_t>(p,big);
    case 5:return read<int32_t>(p,big);case 6:return read<uint32_t>(p,big);
    case 7:return read<float>(p,big);case 8:return read<double>(p,big);
    default:throw std::runtime_error("Unsupported field datatype");
  }
}
static std::vector<Point> decode(const Cloud &m,uint16_t sid,bool require_time,const std::string &unit) {
  std::map<std::string,sensor_msgs::msg::PointField> f;
  const std::array<size_t,9> sizes={0,1,1,2,2,4,4,4,8};
  for(const auto &field:m.fields) f[field.name]=field;
  for(const auto &name:{"x","y","z"})
    if(!f.count(name)||f[name].datatype!=7||f[name].count!=1) throw std::runtime_error("Expected scalar FLOAT32 XYZ");
  if(require_time&&!f.count("timestamp")) throw std::runtime_error("Point mode requires timestamp");
  for(const auto &name:{"x","y","z","intensity","tag","line","timestamp"}) if(f.count(name)) {
    const auto &v=f[name];
    if(v.count!=1||v.datatype<1||v.datatype>8||uint64_t(v.offset)+sizes[v.datatype]>m.point_step)
      throw std::runtime_error("Invalid point field layout");
  }
  if(uint64_t(m.width)*m.point_step>m.row_step||uint64_t(m.row_step)*m.height>m.data.size())
    throw std::runtime_error("Truncated organized cloud");
  std::vector<Point> out; out.reserve(size_t(m.width)*m.height);
  for(uint32_t row=0;row<m.height;++row) for(uint32_t col=0;col<m.width;++col) {
    const auto *p=m.data.data()+size_t(row)*m.row_step+size_t(col)*m.point_step;
    auto get=[&](const std::string &name,double fallback=0.) {
      auto it=f.find(name);return it==f.end()?fallback:number(p+it->second.offset,it->second.datatype,m.is_bigendian);
    };
    Point a{float(get("x")),float(get("y")),float(get("z")),float(get("intensity")),
      uint8_t(get("tag")),uint8_t(get("line")),get("timestamp",double(ns(m.header.stamp))),sid};
    if(f.count("timestamp")) {
      if(unit=="seconds")a.timestamp*=1e9;
      else if(unit=="offset_nanoseconds")a.timestamp+=ns(m.header.stamp);
      else if(unit=="offset_seconds")a.timestamp=a.timestamp*1e9+ns(m.header.stamp);
      else if(unit!="nanoseconds")throw std::runtime_error("Invalid point time unit");
    }
    const Vec xyz(a.x,a.y,a.z);
    if(xyz.allFinite()&&std::isfinite(a.timestamp)&&xyz.norm()>.05)out.push_back(a);
  }
  return out;
}
class Fusion : public rclcpp::Node {
  std::string mode_,unit_,base_,fixed_; std::array<std::string,2> frames_,input_frames_;
  double slop_,max_age_,duration_,odom_age_,wait_,interval_,rate_,rmin_,rmax_,hx_,hy_,voxel_,zmin_,zmax_,window_;
  int queue_size_; bool prefer_latest_pair_; std::array<std::deque<Frame>,2> queues_;
  struct CachedCloud {int64_t end;std::vector<Point> points;};
  std::array<std::deque<CachedCloud>,2> history_;
  std::array<double,2> receipts_{{-1,-1}};std::array<int64_t,2> stamps_{{-1,-1}};
  struct Pending {std::array<Frame,2> pair;std::array<std::vector<Point>,2> clouds;int64_t ref;double started;};
  std::unique_ptr<Pending> pending_;int64_t previous_ref_=-1,last_slot_=-1,slot_origin_=-1;
  std::map<std::string,uint64_t> stats_;
  std::deque<double> costs_,deltas_,times_;
  double last_output_=-1,cpu_time_=mono(),cpu_usage_=0;
  std::string error_="Waiting for both sensors";
  tf2_ros::Buffer buffer_;tf2_ros::TransformListener listener_;
  std::array<rclcpp::Subscription<Cloud>::SharedPtr,2> subs_;
  rclcpp::Publisher<Cloud>::SharedPtr pub_,obstacles_;
  rclcpp::Publisher<diagnostic_msgs::msg::DiagnosticArray>::SharedPtr diag_;
  rclcpp::TimerBase::SharedPtr timer_,diag_timer_;
  geometry_msgs::msg::TransformStamped tf(const std::string &to,const std::string &from,int64_t t=0) {
    return buffer_.lookupTransform(to,from,rclcpp::Time(t,RCL_ROS_TIME));
  }
  bool pair(std::array<Frame,2> &out) {
    while(!queues_[0].empty()&&!queues_[1].empty()) {
      const auto delta=queues_[0].front().stamp-queues_[1].front().stamp;
      if(std::abs(delta)<=slop_*1e9) {
        for(int i=0;i<2;++i){out[i]=queues_[i].front();queues_[i].pop_front();}return true;
      }
      queues_[delta<0?0:1].pop_front();++stats_["sync_dropped"];
    }return false;
  }
  static void push(std::deque<double> &q,double v){q.push_back(v);if(q.size()>200)q.pop_front();}
  void receive(Cloud::ConstSharedPtr m,int i) {
    if(m->header.frame_id!=input_frames_[i]){error_="Unexpected input frame";++stats_["data_dropped"];return;}
    const auto stamp=ns(m->header.stamp);
    if(stamp<=stamps_[i]){error_="Non-increasing acquisition timestamp";++stats_["data_dropped"];return;}
    if(int(queues_[i].size())>=queue_size_){queues_[i].pop_front();++stats_["queue_dropped"];}
    queues_[i].push_back({stamp,m});stamps_[i]=stamp;receipts_[i]=mono();
    ++stats_[i?"received_197":"received_116"];
  }
  void prepare(const std::array<Frame,2> &p) {
    auto pending=std::make_unique<Pending>();pending->pair=p;pending->started=mono();pending->ref=std::max(p[0].stamp,p[1].stamp);
    for(int i=0;i<2;++i) {
      auto &points=pending->clouds[i];points=decode(*p[i].msg,i?197:116,mode_=="point",unit_);
      if(points.empty())throw std::runtime_error("Sensor has no finite nonzero returns");
      if(mode_=="point")for(const auto &a:points) {
        if(a.timestamp<p[i].stamp-1e6||a.timestamp>p[i].stamp+duration_*1e9)
          throw std::runtime_error("Point clock/unit or scan duration mismatch");
        pending->ref=std::max(pending->ref,int64_t(std::llround(a.timestamp)));
      }
    }
    if(window_>0) {
      const int64_t cutoff=pending->ref-std::llround(window_*1e9);
      for(int i=0;i<2;++i) {
        auto &points=pending->clouds[i];auto &history=history_[i];
        int64_t end=0;for(const auto &a:points)end=std::max(end,int64_t(std::llround(a.timestamp)));
        history.push_back({end,std::move(points)});points.clear();
        while(!history.empty()&&(history.front().end<cutoff||int(history.size())>queue_size_+1))history.pop_front();
        size_t count=0;for(const auto &cloud:history)count+=cloud.points.size();points.reserve(count);
        // Prefer fresh returns in voxel filtering, but deskew all retained points
        // at their original acquisition times into the current reference pose.
        for(auto cloud=history.rbegin();cloud!=history.rend();++cloud)
          for(const auto &a:cloud->points) {
            const int64_t at=std::llround(a.timestamp);
            if(at>=cutoff&&at<=pending->ref)points.push_back(a);
          }
      }
    }
    pending_=std::move(pending);
  }
  std::vector<Point> transform(Pending &p,int64_t clock_ns) {
    if(previous_ref_>=0&&p.ref<=previous_ref_)throw std::runtime_error("Non-increasing output reference time");
    if(mode_!="static") {
      const auto latest=tf(fixed_,base_);const double age=(clock_ns-ns(latest.header.stamp))/1e9;
      if(age<0||age>=odom_age_)throw std::runtime_error("Odometry TF is stale");
    }
    std::vector<int64_t> knots;std::vector<Vec> translations;std::vector<Quat> rotations;Pose reference_inv=Pose::Identity();
    if(mode_=="point") {
      int64_t first=p.ref;
      for(const auto &cloud:p.clouds)for(const auto &a:cloud)first=std::min(first,int64_t(std::llround(a.timestamp)));
      const int count=std::max(2,int(std::ceil((p.ref-first)/(interval_*1e9)))+1);
      for(int j=0;j<count;++j) {
        const int64_t t=first+std::llround(double(p.ref-first)*j/(count-1));knots.push_back(t);
        if(j&&knots[j]<=knots[j-1])throw std::runtime_error("Pose knots must be strictly ordered");
        const Pose m=pose(tf(fixed_,base_,t));translations.push_back(m.translation());rotations.emplace_back(m.linear());
        if(j==count-1)reference_inv=m.inverse();
      }
    }
    std::vector<Point> output;output.reserve(p.clouds[0].size()+p.clouds[1].size());
    for(int i=0;i<2;++i) {
      const Pose extrinsic=mode_=="point"?pose(tf(base_,frames_[i],p.ref)):
        (mode_=="static"?pose(tf(base_,frames_[i])):pose(buffer_.lookupTransform(base_,rclcpp::Time(p.ref,RCL_ROS_TIME),
            frames_[i],rclcpp::Time(p.pair[i].stamp,RCL_ROS_TIME),fixed_)));
      for(auto a:p.clouds[i]) {
        Vec xyz=extrinsic*Vec(a.x,a.y,a.z);
        if(mode_=="point") {
          const int64_t t=std::llround(a.timestamp);
          if(t<knots.front()||t>knots.back())throw std::runtime_error("Point timestamp outside odometry coverage");
          auto index=std::upper_bound(knots.begin(),knots.end(),t)-knots.begin()-1;
          index=std::min(index,decltype(index)(knots.size()-2));
          const double u=double(t-knots[index])/double(knots[index+1]-knots[index]);
          // Match the Python implementation's normalized lerp threshold.
          Quat b=rotations[index+1];const auto &a_q=rotations[index];
          double dot=a_q.dot(b);if(dot<0){b.coeffs()*=-1;dot=-dot;}
          Quat q;if(dot>.9995){q.coeffs()=(1-u)*a_q.coeffs()+u*b.coeffs();q.normalize();}
          else q=a_q.slerp(u,b).normalized();
          xyz=reference_inv*(q*xyz+(1-u)*translations[index]+u*translations[index+1]);
        }
        a.x=float(xyz.x());a.y=float(xyz.y());a.z=float(xyz.z());output.push_back(a);
      }
    }return output;
  }
  std::vector<Point> clean(const std::vector<Point> &points) {
    std::unordered_set<Cell,CellHash> seen;if(voxel_>0)seen.reserve(points.size());
    std::vector<Point> out;out.reserve(points.size());
    for(const auto &p:points) {
      const double r=std::hypot(p.x,p.y);
      if(!std::isfinite(p.x)||!std::isfinite(p.y)||!std::isfinite(p.z)||r<rmin_||r>rmax_||
         (std::abs(p.x)<=hx_&&std::abs(p.y)<=hy_))continue;
      if(voxel_>0) {
        // Python's voxel input is FLOAT32; keep its boundary rounding exactly.
        const Vec v(double(p.x/float(voxel_)),double(p.y/float(voxel_)),double(p.z/float(voxel_)));
        if((v.array().abs()>double(std::numeric_limits<int64_t>::max()/2)).any())throw std::runtime_error("Voxel index overflow");
        if(!seen.insert({int64_t(std::floor(v.x())),int64_t(std::floor(v.y())),int64_t(std::floor(v.z())),p.sensor_id}).second)continue;
      }out.push_back(p);
    }return out;
  }
  void publish(const rclcpp::Publisher<Cloud>::SharedPtr &publisher,const std::vector<Point> &points,int64_t reference) {
    Cloud m;m.header.frame_id=base_;m.header.stamp=rclcpp::Time(reference,RCL_ROS_TIME);m.height=1;m.width=points.size();
    const std::array<std::string,8> names={"x","y","z","intensity","tag","line","timestamp","sensor_id"};
    const std::array<uint32_t,8> offsets={0,4,8,12,16,17,18,26};const std::array<uint8_t,8> types={7,7,7,7,2,2,8,4};
    for(int i=0;i<8;++i){sensor_msgs::msg::PointField f;f.name=names[i];f.offset=offsets[i];f.datatype=types[i];f.count=1;m.fields.push_back(f);}
    m.point_step=28;m.row_step=28*m.width;m.is_dense=true;m.is_bigendian=false;m.data.resize(m.row_step);
    // Explicit packing: C++ struct padding must never leak into the ROS layout.
    for(size_t i=0;i<points.size();++i) {
      const auto &p=points[i];auto *d=m.data.data()+i*28;
      std::memcpy(d,&p.x,4);std::memcpy(d+4,&p.y,4);std::memcpy(d+8,&p.z,4);std::memcpy(d+12,&p.intensity,4);
      d[16]=p.tag;d[17]=p.line;std::memcpy(d+18,&p.timestamp,8);std::memcpy(d+26,&p.sensor_id,2);
    }publisher->publish(std::move(m));
  }
  int64_t rate_slot(int64_t stamp) {
    if(slot_origin_<0)slot_origin_=stamp;
    const int64_t period=std::max(int64_t(1),int64_t(1e9/rate_));
    // Center bins on the first acquisition time. Epoch-aligned bin edges can
    // discard native-rate scans when their timestamps jitter around an edge.
    return (stamp-slot_origin_+period/2)/period;
  }
  void process() {
    const double now=mono();
    for(auto t:receipts_)if(t<0||now-t>max_age_){error_="Missing/stale sensor; no single-sensor fallback";pending_.reset();for(auto &q:queues_)q.clear();for(auto &h:history_)h.clear();slot_origin_=-1;last_slot_=-1;return;}
    if(!pending_) {
      std::array<Frame,2> p,newer;if(!pair(p))return;
      // A slower odometry TF may release several scans at once. In FIFO mode,
      // retain those intermediate pairs instead of discarding half of a 20 Hz stream.
      if(prefer_latest_pair_)while(pair(newer)){p=newer;++stats_["superseded_pairs"];}
      const int64_t slot=rate_slot(std::max(p[0].stamp,p[1].stamp));
      if(last_slot_>=0&&slot<=last_slot_){++stats_["rate_dropped"];return;}
      try{prepare(p);}catch(const std::exception &e){error_=e.what();++stats_["data_dropped"];return;}
    }
    if(now-pending_->started>wait_){++stats_["tf_dropped"];pending_.reset();return;}
    const int64_t clock_ns=get_clock()->now().nanoseconds();const double age=(clock_ns-pending_->ref)/1e9;
    if(age>max_age_||age<-.1){error_="Acquisition timestamp stale or in future";++stats_["data_dropped"];pending_.reset();return;}
    const double started=mono();std::vector<Point> merged;
    try {merged=clean(transform(*pending_,clock_ns));}
    catch(const std::exception &e){error_="TF/odometry: "+std::string(e.what());return;}
    if(merged.empty()){error_="Both clouds empty after filtering";++stats_["data_dropped"];pending_.reset();return;}
    publish(pub_,merged,pending_->ref);std::vector<Point> obstacle;obstacle.reserve(merged.size());
    for(const auto &p:merged)if(p.z>=zmin_&&p.z<=zmax_)obstacle.push_back(p);
    publish(obstacles_,obstacle,pending_->ref);push(costs_,(mono()-started)*1000);
    push(deltas_,std::abs(pending_->pair[0].stamp-pending_->pair[1].stamp)/1e6);
    last_output_=mono();push(times_,last_output_);
    last_slot_=rate_slot(std::max(pending_->pair[0].stamp,pending_->pair[1].stamp));
    previous_ref_=pending_->ref;++stats_["published"];
    stats_["points_116"]=pending_->clouds[0].size();stats_["points_197"]=pending_->clouds[1].size();
    stats_["merged_points"]=merged.size();stats_["obstacle_points"]=obstacle.size();error_.clear();pending_.reset();
  }
  static double percentile(std::deque<double> q,double p) {
    if(q.empty())return 0;
    std::sort(q.begin(),q.end());const double idx=p*(q.size()-1);const size_t i=size_t(idx);
    return q[i]+(q[std::min(i+1,q.size()-1)]-q[i])*(idx-i);
  }
  void diagnostics() {
    const double now=mono();rusage usage{};getrusage(RUSAGE_SELF,&usage);
    const double cpu=usage.ru_utime.tv_sec+usage.ru_utime.tv_usec/1e6+usage.ru_stime.tv_sec+usage.ru_stime.tv_usec/1e6;
    const double percent=100*(cpu-cpu_usage_)/std::max(now-cpu_time_,1e-9);cpu_usage_=cpu;cpu_time_=now;
    const bool healthy=last_output_>=0&&now-last_output_<1.;std::ostringstream json;json.precision(12);json<<"{";
    for(const auto &s:stats_)json<<'"'<<s.first<<"\":"<<s.second<<',';
    double delta_mean=0;for(auto v:deltas_)delta_mean+=v;if(!deltas_.empty())delta_mean/=deltas_.size();
    json<<"\"accumulation_window_s\":"<<window_<<",\"queue_policy\":\""<<(prefer_latest_pair_?"latest":"fifo")<<"\",\"queued_116\":"<<queues_[0].size()
      <<",\"queued_197\":"<<queues_[1].size()<<",\"implementation\":\"cpp\",\"mode\":\""<<mode_<<"\",\"source_ages_s\":["<<now-receipts_[0]<<','<<now-receipts_[1]
      <<"],\"output_age_s\":"<<(last_output_<0?-1:now-last_output_)<<",\"pair_delta_mean_ms\":"<<delta_mean
      <<",\"pair_delta_p95_ms\":"<<percentile(deltas_,.95)<<",\"processing_p95_ms\":"<<percentile(costs_,.95)
      <<",\"output_hz\":"<<(times_.size()>1?(times_.size()-1)/(times_.back()-times_.front()):0.)
      <<",\"peak_rss_kib\":"<<usage.ru_maxrss<<",\"cpu_percent_one_core\":"<<percent
      <<",\"healthy\":"<<(healthy?"true":"false")<<",\"last_error\":\"";
    for(char ch:error_) {if(ch=='"'||ch=='\\')json<<'\\';if(ch=='\n')json<<"\\n";else if(ch=='\r')json<<"\\r";else json<<ch;}json<<"\"}";
    diagnostic_msgs::msg::DiagnosticStatus status;status.name="H7 dual MID-360S fusion";status.hardware_id="116+197";
    status.level=healthy&&error_.empty()?0:1;status.message=error_.empty()?"Publishing C++ compensated clouds":error_;
    diagnostic_msgs::msg::KeyValue kv;kv.key="summary";kv.value=json.str();status.values.push_back(kv);
    diagnostic_msgs::msg::DiagnosticArray m;m.header.stamp=get_clock()->now();m.status.push_back(status);diag_->publish(m);
  }
public:
  Fusion():Node("dual_lidar_fusion"),buffer_(get_clock()),listener_(buffer_) {
    auto text=[&](const char *key,const char *value){return declare_parameter<std::string>(key,value);};
    auto number=[&](const char *key,double value){return declare_parameter<double>(key,value);};
    mode_=text("compensation_mode","point");unit_=text("point_time_unit","nanoseconds");base_=text("base_frame","base_footprint");fixed_=text("fixed_frame","odom");
    frames_={text("frame_116","lidar_front_left_scan"),text("frame_197","lidar_rear_right_scan")};
    input_frames_={declare_parameter<std::string>("input_frame_116","livox_frame"),
                   declare_parameter<std::string>("input_frame_197","livox_frame")};
    slop_=number("sync_slop_s",.02);queue_size_=declare_parameter<int>("queue_size",8);
    prefer_latest_pair_=declare_parameter<bool>("prefer_latest_pair",true);
    max_age_=number("max_input_age_s",.7);duration_=number("max_scan_duration_s",.15);odom_age_=number("max_odom_age_s",.3);
    wait_=number("tf_wait_s",.45);interval_=number("pose_interval_s",.01);rate_=number("publish_rate_hz",10.);
    window_=number("accumulation_window_s",0.);
    rmin_=number("range_min_m",.5);rmax_=number("range_max_m",20.);hx_=number("body_half_x_m",.39);hy_=number("body_half_y_m",.32);
    voxel_=number("voxel_size_m",.03);zmin_=number("obstacle_min_height_m",.03);zmax_=number("obstacle_max_height_m",1.8);
    if((mode_!="point"&&mode_!="frame"&&mode_!="static")||slop_<=0||slop_>.05||queue_size_<2||interval_<=0||interval_>.02||rate_<=0||rmin_<=0||rmin_>=rmax_||zmin_>=zmax_||window_<0||window_>duration_||(window_>0&&mode_!="point"))
      throw std::runtime_error("Invalid mapping configuration");
    for(const auto &key:{"received_116","received_197","published","sync_dropped","queue_dropped","rate_dropped","superseded_pairs","tf_dropped","data_dropped"})stats_[key]=0;
    auto qos=rclcpp::SensorDataQoS().keep_last(prefer_latest_pair_?1:queue_size_);
    subs_[0]=create_subscription<Cloud>(text("input_116","/livox/lidar_192_168_1_116"),qos,[this](Cloud::ConstSharedPtr m){receive(m,0);});
    subs_[1]=create_subscription<Cloud>(text("input_197","/livox/lidar_192_168_1_197"),qos,[this](Cloud::ConstSharedPtr m){receive(m,1);});
    pub_=create_publisher<Cloud>("/points_merged",qos);obstacles_=create_publisher<Cloud>("/points_obstacles",qos);
    diag_=create_publisher<diagnostic_msgs::msg::DiagnosticArray>("/h7_mapping/diagnostics",10);
    timer_=create_wall_timer(std::chrono::milliseconds(5),[this]{process();});diag_timer_=create_wall_timer(std::chrono::seconds(1),[this]{diagnostics();});
    RCLCPP_INFO(get_logger(),"Native fusion mode=%s, limit=%.1f Hz; no TF or motion commands",mode_.c_str(),rate_);
  }
};
int main(int argc,char **argv){rclcpp::init(argc,argv);try{rclcpp::spin(std::make_shared<Fusion>());}catch(const std::exception &e){fprintf(stderr,"Fusion error: %s\n",e.what());rclcpp::shutdown();return 1;}rclcpp::shutdown();return 0;}
